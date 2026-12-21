// Copyright (C) Parity Technologies (UK) Ltd.
// SPDX-License-Identifier: Apache-2.0

//! Sparse, authenticated NOMT state used inside the validation Wasm.
//!
//! A verified root alone does not authenticate omitted values. Every returned
//! value or absence is checked for its actual key, independently of proof order.

use alloc::{
	collections::BTreeMap,
	format,
	string::{String, ToString},
	vec::Vec,
};
use nomt_core::{
	hasher::{Blake3Hasher, ValueHasher},
	proof::{PathProofTerminal, VerifiedMultiProof},
	trie_pos::TriePosition,
};
use sp_core::storage::{ChildInfo, StateVersion};
use sp_state_machine::{
	BackendTransaction, DeltaKeyOp, EstimationTrie, NomtCompactProof, MAX_NOMT_PROOF_BYTES,
};

const UNSUPPORTED_CHILD: &str = "NOMT validation does not support child storage";
const UNSUPPORTED_RANGE: &str = "NOMT range is not proven empty";

pub(super) struct NomtProofSizeProvider;

impl sp_trie::ProofSizeProvider for NomtProofSizeProvider {
	fn estimate_encoded_size(&self) -> usize {
		// The native recorder uses exactly this conservative protocol bound.
		// The runtime must not reclaim weights from differences of this bound.
		MAX_NOMT_PROOF_BYTES
	}
}

#[derive(Debug)]
pub(super) struct NomtValidationBackend {
	reads: BTreeMap<Vec<u8>, Option<Vec<u8>>>,
	proof: VerifiedMultiProof,
	// These scopes come only from an already authenticated multiproof. They
	// allow a narrowly supported range operation: proving a whole prefix empty.
	scopes: Vec<(TriePosition, PathProofTerminal)>,
}

fn check_key(key: &[u8]) -> Result<(), String> {
	if key.is_empty() || key.len() > nomt_core::trie::MAX_KEY_PATH_LEN {
		return Err("NOMT stored keys must contain 1..=1024 bytes".into());
	}
	Ok(())
}

impl NomtValidationBackend {
	pub(super) fn new(compact: NomtCompactProof, root: [u8; 32]) -> Result<Self, String> {
		compact
			.validate_shape()
			.map_err(|error| format!("Invalid NOMT proof format: {error}"))?;
		let proof = nomt_core::proof::verify_multi_proof::<Blake3Hasher>(&compact.proof, root)
			.map_err(|error| format!("Invalid NOMT parent proof: {error:?}"))?;

		let mut scopes = Vec::with_capacity(compact.proof.paths.len());
		for path in compact.proof.paths {
			match &path.terminal {
				PathProofTerminal::Leaf(leaf) => check_key(&leaf.key_path)?,
				PathProofTerminal::CollisionLeaf(leaf, entries) => {
					check_key(&leaf.key_path)?;
					if entries.iter().any(|(len, _)| *len == 0) {
						return Err("Invalid empty collision key".into());
					}
				},
				PathProofTerminal::Terminator(_) => {},
			}
			// Core verification validated decoded terminal bounds before path().
			let mut bits = path.terminal.path().to_bitvec();
			bits.resize(path.depth as usize, false);
			scopes.push((TriePosition::from_bitslice(&bits), path.terminal));
		}
		if scopes.is_empty() {
			// Core accepts an empty multiproof only against the empty NOMT root.
			scopes.push((TriePosition::new(), PathProofTerminal::Terminator(TriePosition::new())));
		}

		let mut reads = BTreeMap::new();
		for (key, value) in compact.values {
			let authenticated = match &value {
				Some(value) => proof.confirm_value(&key, Blake3Hasher::hash_value(value)),
				None => proof.confirm_nonexistence(&key),
			}
			.map_err(|_| "Supplied NOMT value is outside the proof".to_string())?;
			if !authenticated {
				return Err("Supplied NOMT value or absence is false".into());
			}
			reads.insert(key, value);
		}
		Ok(Self { reads, proof, scopes })
	}

	pub(super) fn proof_size_provider(&self) -> NomtProofSizeProvider {
		NomtProofSizeProvider
	}

	fn read_value(&self, key: &[u8]) -> Result<Option<Vec<u8>>, String> {
		check_key(key)?;
		if let Some(value) = self.reads.get(key) {
			return Ok(value.clone());
		}
		// Unprovided bytes are not absence. A write-only proof may legitimately
		// omit an old value, but trying to read that value must reject the PoV.
		match self.proof.confirm_nonexistence(&key.to_vec()) {
			Ok(true) => Ok(None),
			Ok(false) => Err("NOMT witness omitted a required present value".into()),
			Err(_) => Err("NOMT read is outside the authenticated proof".into()),
		}
	}

	fn update_root<'a>(
		&self,
		delta: impl Iterator<Item = (&'a [u8], Option<&'a [u8]>)>,
	) -> Result<[u8; 32], String> {
		let mut updates = Vec::new();
		for (key, value) in delta {
			check_key(key)?;
			updates.push((key.to_vec(), value.map(Blake3Hasher::hash_value)));
		}
		// Core rejects duplicate/out-of-order and out-of-scope updates. All
		// calls use the same immutable parent proof, including root recalculation
		// after nested transaction rollback.
		nomt_core::proof::verify_multi_proof_update::<Blake3Hasher>(&self.proof, updates)
			.map_err(|error| format!("Invalid NOMT state delta: {error:?}"))
	}

	fn proves_empty_prefix(&self, prefix: &[u8]) -> bool {
		if prefix.is_empty() || prefix.len() > nomt_core::trie::MAX_KEY_PATH_LEN {
			return false;
		}
		let prefix_key = prefix.to_vec();
		self.scopes.iter().any(|(scope, terminal)| {
			// A proof for a descendant can omit siblings within the prefix. Only
			// an ancestor/equal terminal authenticates the ENTIRE prefix range.
			if usize::from(scope.depth()) > prefix.len() * 8 || !scope.subtrie_contains(&prefix_key)
			{
				return false;
			}
			match terminal {
				PathProofTerminal::Terminator(_) => true,
				PathProofTerminal::Leaf(leaf) => !leaf.key_path.starts_with(prefix),
				PathProofTerminal::CollisionLeaf(leaf, entries) => {
					entries.iter().all(|(len, _)| {
						let mut key = leaf.key_path.clone();
						key.resize(usize::from(*len), 0);
						!key.starts_with(prefix)
					})
				},
			}
		})
	}
}

/// Constructed only after authenticating that the entire requested prefix is empty.
pub(super) struct NomtEmptyIter;

impl<H: sp_core::Hasher> sp_state_machine::StorageIterator<H> for NomtEmptyIter
where
	H::Out: codec::Codec + Ord,
{
	type Backend = NomtValidationBackend;
	type Error = String;
	fn next_key(&mut self, _: &Self::Backend) -> Option<Result<Vec<u8>, String>> {
		None
	}
	fn next_pair(&mut self, _: &Self::Backend) -> Option<Result<(Vec<u8>, Vec<u8>), String>> {
		None
	}
	fn was_complete(&self) -> bool {
		true
	}
}

impl<H: sp_core::Hasher> sp_state_machine::Backend<H> for NomtValidationBackend
where
	H::Out: codec::Codec + Ord,
{
	type Error = String;
	type TrieBackendStorage = sp_state_machine::DummyTrieBackend;
	type RawIter = NomtEmptyIter;

	fn storage(&self, key: &[u8]) -> Result<Option<Vec<u8>>, Self::Error> {
		self.read_value(key)
	}
	fn storage_hash(&self, key: &[u8]) -> Result<Option<H::Out>, Self::Error> {
		// Externalities hashes are the runtime's hasher, not the internal Blake3 commitment.
		Ok(self.read_value(key)?.map(|value| H::hash(&value)))
	}
	fn exists_storage(&self, key: &[u8]) -> Result<bool, Self::Error> {
		Ok(self.read_value(key)?.is_some())
	}
	fn hint_write(&self, key: &[u8]) {
		check_key(key).expect("Invalid NOMT write key");
		self.proof
			.find_index_for(&key.to_vec())
			.expect("NOMT write is outside the proof");
	}
	fn child_storage(&self, _: &ChildInfo, _: &[u8]) -> Result<Option<Vec<u8>>, Self::Error> {
		Err(UNSUPPORTED_CHILD.into())
	}
	fn child_storage_hash(&self, _: &ChildInfo, _: &[u8]) -> Result<Option<H::Out>, Self::Error> {
		Err(UNSUPPORTED_CHILD.into())
	}
	fn exists_child_storage(&self, _: &ChildInfo, _: &[u8]) -> Result<bool, Self::Error> {
		Err(UNSUPPORTED_CHILD.into())
	}
	fn closest_merkle_value(
		&self,
		_: &[u8],
	) -> Result<Option<sp_trie::MerkleValue<H::Out>>, Self::Error> {
		Err("NOMT closest-Merkle queries are unsupported".into())
	}
	fn child_closest_merkle_value(
		&self,
		_: &ChildInfo,
		_: &[u8],
	) -> Result<Option<sp_trie::MerkleValue<H::Out>>, Self::Error> {
		Err(UNSUPPORTED_CHILD.into())
	}
	fn next_storage_key(&self, _: &[u8]) -> Result<Option<Vec<u8>>, Self::Error> {
		Err("NOMT successor requires an authenticated range proof".into())
	}
	fn next_child_storage_key(
		&self,
		_: &ChildInfo,
		_: &[u8],
	) -> Result<Option<Vec<u8>>, Self::Error> {
		Err(UNSUPPORTED_CHILD.into())
	}
	fn storage_root<'a>(
		&self,
		delta: impl Iterator<Item = (&'a [u8], Option<&'a [u8]>)>,
		_: StateVersion,
	) -> (H::Out, BackendTransaction<H>) {
		let root = self.update_root(delta).expect("Invalid NOMT execution delta");
		(sp_core::hash::convert_hash(&root), BackendTransaction::dummy())
	}
	fn child_storage_root<'a>(
		&self,
		_: &ChildInfo,
		_: impl Iterator<Item = (&'a [u8], Option<&'a [u8]>)>,
		_: StateVersion,
	) -> Option<(H::Out, bool, BackendTransaction<H>)> {
		panic!("{UNSUPPORTED_CHILD}")
	}
	fn record_proof_for_dirty_keys<'a>(
		&self,
		delta: impl Iterator<Item = (&'a [u8], DeltaKeyOp)>,
		_: &mut Option<EstimationTrie<H>>,
		_: StateVersion,
	) {
		// Size accounting is constant for NOMT. Check each affected path against the
		// authenticated parent, even when a write will later be rolled back.
		for (key, _) in delta {
			<Self as sp_state_machine::Backend<H>>::hint_write(self, key);
		}
	}
	fn record_proof_for_child_dirty_keys<'a>(
		&self,
		_: &ChildInfo,
		_: impl Iterator<Item = (&'a [u8], DeltaKeyOp)>,
		_: &mut Option<EstimationTrie<H>>,
		_: StateVersion,
	) {
		panic!("{UNSUPPORTED_CHILD}")
	}
	fn raw_iter(&self, args: sp_state_machine::IterArgs) -> Result<Self::RawIter, Self::Error> {
		assert!(args.child_info.is_none(), "{UNSUPPORTED_CHILD}");
		let prefix = args.prefix.expect("NOMT global iteration is unsupported");
		// Externalities swallows an iterator construction error during clear_prefix.
		// A trap is required to reject an incomplete or unsupported range proof.
		assert!(self.proves_empty_prefix(prefix), "{UNSUPPORTED_RANGE}");
		Ok(NomtEmptyIter)
	}
	fn register_overlay_stats(&self, _: &sp_state_machine::StateMachineStats) {}
	fn usage_info(&self) -> sp_state_machine::UsageInfo {
		sp_state_machine::UsageInfo::empty()
	}
}

#[cfg(test)]
#[path = "nomt_backend/tests.rs"]
mod tests;
