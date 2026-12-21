use super::*;
use alloc::vec;
use codec::{Decode, Encode};
use nomt_core::{
	hasher::NodeHasher,
	proof::{MultiPathProof, MultiProof, SiblingChunk},
	trie::{InternalData, LeafData},
};
use sp_core::{Blake2Hasher, Hasher};
use sp_externalities::Externalities;
use sp_state_machine::{
	Backend, IterArgs, OverlayedChanges, StorageIterator, NOMT_COMPACT_PROOF_VERSION,
};

fn leaf(key: &[u8], value: &[u8]) -> LeafData {
	LeafData {
		key_path: key.to_vec(),
		value_hash: Blake3Hasher::hash_value(value),
		collision: false,
	}
}

fn compact(proof: MultiProof, values: Vec<(Vec<u8>, Option<Vec<u8>>)>) -> NomtCompactProof {
	NomtCompactProof { version: NOMT_COMPACT_PROOF_VERSION, proof, values }
}

fn single_leaf() -> (NomtCompactProof, [u8; 32]) {
	let leaf = leaf(b"account", b"old value");
	let root = Blake3Hasher::hash_leaf(&leaf);
	(
		compact(
			MultiProof {
				paths: vec![MultiPathProof { terminal: PathProofTerminal::Leaf(leaf), depth: 0 }],
				sibling_chunks: vec![],
			},
			vec![(b"account".to_vec(), Some(b"old value".to_vec()))],
		),
		root,
	)
}

fn partial_two_leaf() -> (NomtCompactProof, [u8; 32]) {
	let left = leaf(&[0x20], b"left");
	let right = leaf(&[0xa0], b"right");
	let root = Blake3Hasher::hash_internal(
		&InternalData {
			left: Blake3Hasher::hash_leaf(&left),
			right: Blake3Hasher::hash_leaf(&right),
		},
		TriePosition::new().path(),
	);
	(
		compact(
			MultiProof {
				paths: vec![MultiPathProof { terminal: PathProofTerminal::Leaf(left), depth: 1 }],
				sibling_chunks: vec![SiblingChunk::Sibling(Blake3Hasher::hash_leaf(&right))],
			},
			vec![(vec![0x20], Some(b"left".to_vec()))],
		),
		root,
	)
}

#[test]
fn values_absence_and_runtime_hash_are_authenticated() {
	let (proof, root) = single_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	assert_eq!(backend.read_value(b"account").unwrap(), Some(b"old value".to_vec()));
	assert_eq!(backend.read_value(b"missing").unwrap(), None);
	assert_eq!(
		<NomtValidationBackend as Backend<Blake2Hasher>>::storage_hash(&backend, b"account")
			.unwrap(),
		Some(Blake2Hasher::hash(b"old value"))
	);
	assert!(<NomtValidationBackend as Backend<Blake2Hasher>>::exists_storage(&backend, b"account")
		.unwrap());
	assert!(!<NomtValidationBackend as Backend<Blake2Hasher>>::exists_storage(
		&backend, b"missing"
	)
	.unwrap());
}

#[test]
fn omitted_present_bytes_never_become_absence() {
	let (mut proof, root) = single_leaf();
	proof.values.clear(); // A write-only proof may omit bytes; a later read may not.
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	assert!(backend.read_value(b"account").is_err());
	assert!(<NomtValidationBackend as Backend<Blake2Hasher>>::exists_storage(&backend, b"account")
		.is_err());
	assert!(<NomtValidationBackend as Backend<Blake2Hasher>>::storage_hash(&backend, b"account")
		.is_err());
	assert_eq!(backend.read_value(b"actually absent").unwrap(), None);
}

#[test]
fn false_absence_wrong_value_and_duplicate_values_are_rejected() {
	let (proof, root) = single_leaf();
	let mut false_absence = proof.clone();
	false_absence.values[0].1 = None;
	assert!(NomtValidationBackend::new(false_absence, root).is_err());
	let mut false_value = proof.clone();
	false_value.values[0].1 = Some(b"forged".to_vec());
	assert!(NomtValidationBackend::new(false_value, root).is_err());
	let mut duplicate = proof;
	duplicate.values.push(duplicate.values[0].clone());
	assert!(NomtValidationBackend::new(duplicate, root).is_err());
}

#[test]
fn wrong_root_version_and_malformed_terminal_are_rejected() {
	let (proof, mut root) = single_leaf();
	root[0] ^= 1;
	assert!(NomtValidationBackend::new(proof, root).is_err());
	let (mut proof, root) = single_leaf();
	proof.version = 0;
	assert!(NomtValidationBackend::new(proof, root).is_err());
	let (mut proof, root) = single_leaf();
	let encoded = (vec![0u8], 8192u16, 0u8).encode();
	// The codec now rejects an impossible depth before it can reach validation.
	assert!(TriePosition::decode(&mut &encoded[..]).is_err());
	// A well-formed terminator still cannot replace a committed leaf.
	proof.proof.paths[0].terminal = PathProofTerminal::Terminator(TriePosition::new());
	let proof = NomtCompactProof::decode(&mut &proof.encode()[..]).unwrap();
	assert!(NomtValidationBackend::new(proof, root).is_err());
}

#[test]
fn out_of_scope_reads_and_writes_are_rejected() {
	let (proof, root) = partial_two_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	assert!(backend.read_value(&[0xa0]).is_err());
	assert!(backend.read_value(&[0xe0]).is_err());
	assert!(backend
		.update_root([(b"\xa0".as_slice(), Some(b"forged".as_slice()))].into_iter())
		.is_err());
	assert!(backend.update_root([(b"\xe0".as_slice(), None)].into_iter()).is_err());
}

fn collision_proof() -> (NomtCompactProof, [u8; 32]) {
	let first = Blake3Hasher::hash_value(b"short");
	let second = Blake3Hasher::hash_value(b"long");
	let collision_root = nomt_core::collisions::build_subtrie::<Blake3Hasher>(
		vec![(vec![0x41], first, false), (vec![0x41, 0], second, false)].into_iter(),
	);
	let collision = LeafData { key_path: vec![0x41], value_hash: collision_root, collision: true };
	let root = Blake3Hasher::hash_leaf(&collision);
	(
		compact(
			MultiProof {
				paths: vec![MultiPathProof {
					terminal: PathProofTerminal::CollisionLeaf(
						collision,
						vec![(1, first), (2, second)],
					),
					depth: 0,
				}],
				sibling_chunks: vec![],
			},
			vec![(vec![0x41], Some(b"short".to_vec())), (vec![0x41, 0], Some(b"long".to_vec()))],
		),
		root,
	)
}

#[test]
fn collision_values_and_absence_are_bound_to_key_lengths() {
	let (proof, root) = collision_proof();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	assert_eq!(backend.read_value(&[0x41]).unwrap(), Some(b"short".to_vec()));
	assert_eq!(backend.read_value(&[0x41, 0]).unwrap(), Some(b"long".to_vec()));
	assert_eq!(backend.read_value(&[0x41, 0, 0]).unwrap(), None);
	assert!(!backend.proves_empty_prefix(&[0x41, 0]));
	assert!(backend.proves_empty_prefix(&[0x42]));
	let root_after_delete =
		backend.update_root([(b"\x41\x00".as_slice(), None)].into_iter()).unwrap();
	assert_eq!(root_after_delete, Blake3Hasher::hash_leaf(&leaf(&[0x41], b"short")));
}

#[test]
fn malformed_and_forged_collision_entries_are_rejected() {
	let (proof, root) = collision_proof();
	for corruption in 0..3 {
		let mut corrupted = proof.clone();
		let PathProofTerminal::CollisionLeaf(_, entries) = &mut corrupted.proof.paths[0].terminal
		else {
			unreachable!()
		};
		match corruption {
			0 => entries[1].0 = entries[0].0,
			1 => entries[1].0 = 1025,
			_ => entries[1].1[0] ^= 1,
		}
		assert!(NomtValidationBackend::new(corrupted, root).is_err());
	}
}

#[test]
fn delta_roots_match_expected_commitments_and_reject_invalid_keys() {
	let (proof, root) = single_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	assert_eq!(backend.update_root(core::iter::empty()).unwrap(), root);
	assert_eq!(
		backend
			.update_root([(b"account".as_slice(), Some(b"new value".as_slice()))].into_iter())
			.unwrap(),
		Blake3Hasher::hash_leaf(&leaf(b"account", b"new value"))
	);
	assert_eq!(
		backend
			.update_root(
				[
					(b"account".as_slice(), None),
					(b"new account".as_slice(), Some(b"inserted".as_slice())),
				]
				.into_iter()
			)
			.unwrap(),
		Blake3Hasher::hash_leaf(&leaf(b"new account", b"inserted"))
	);
	assert!(backend.update_root([(b"".as_slice(), None)].into_iter()).is_err());
	let too_long = vec![0; 1025];
	assert!(backend.update_root([(too_long.as_slice(), None)].into_iter()).is_err());
	assert!(backend
		.update_root([(b"account".as_slice(), None), (b"account".as_slice(), None)].into_iter())
		.is_err());
	assert!(backend
		.update_root([(b"z".as_slice(), None), (b"a".as_slice(), None)].into_iter())
		.is_err());
}

#[test]
fn empty_prefix_requires_complete_terminal_scope() {
	let (proof, root) = partial_two_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	assert!(backend.proves_empty_prefix(&[0x40]));
	assert!(!backend.proves_empty_prefix(&[0x20]));
	assert!(!backend.proves_empty_prefix(&[0xe0])); // An omitted right subtree could contain keys.
	assert!(!backend.proves_empty_prefix(&[]));
	let mut args = IterArgs::default();
	args.prefix = Some(&[0x40]);
	let mut iter =
		<NomtValidationBackend as Backend<Blake2Hasher>>::raw_iter(&backend, args).unwrap();
	assert!(<NomtEmptyIter as StorageIterator<Blake2Hasher>>::was_complete(&iter));
	assert!(
		<NomtEmptyIter as StorageIterator<Blake2Hasher>>::next_key(&mut iter, &backend).is_none()
	);
	let failed = std::panic::catch_unwind(|| {
		let mut args = IterArgs::default();
		args.prefix = Some(&[0xe0]);
		let _ = <NomtValidationBackend as Backend<Blake2Hasher>>::raw_iter(&backend, args);
	});
	assert!(
		failed.is_err(),
		"unknown ranges must trap rather than return an error Ext can swallow"
	);
}

#[test]
fn nested_transactions_and_repeated_roots_use_immutable_parent() {
	let (proof, root) = single_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	let mut overlay = OverlayedChanges::<Blake2Hasher>::default();
	let mut ext = sp_state_machine::Ext::<Blake2Hasher, _>::new(
		&mut overlay,
		&backend,
		None,
		StateVersion::V1,
	);
	ext.storage_start_transaction();
	ext.place_storage(b"account".to_vec(), Some(b"outer".to_vec()));
	ext.storage_start_transaction();
	ext.place_storage(b"account".to_vec(), Some(b"inner".to_vec()));
	ext.storage_commit_transaction().unwrap();
	assert_eq!(ext.storage(b"account"), Some(b"inner".to_vec()));
	assert_eq!(ext.storage_root(), Blake3Hasher::hash_leaf(&leaf(b"account", b"inner")).encode());
	ext.storage_rollback_transaction().unwrap();
	assert_eq!(ext.storage(b"account"), Some(b"old value".to_vec()));
	assert_eq!(ext.storage_root(), root.encode());
	assert_eq!(ext.storage_root(), root.encode());
}

#[test]
fn dirty_key_recording_checks_paths_without_building_a_trie() {
	let (proof, root) = partial_two_leaf();
	let backend = NomtValidationBackend::new(proof, root).expect("Valid test witness");
	let record = |key: &[u8], op| {
		let mut estimation = None;
		<NomtValidationBackend as Backend<Blake2Hasher>>::record_proof_for_dirty_keys(
			&backend,
			core::iter::once((key, op)),
			&mut estimation,
			StateVersion::V1,
		);
		assert!(estimation.is_none());
	};
	for op in [DeltaKeyOp::Updated, DeltaKeyOp::Deleted] {
		record(&[0x20], op);
		record(&[0x40], op);
		assert!(std::panic::catch_unwind(|| record(&[0xa0], op)).is_err());
	}
	assert!(std::panic::catch_unwind(|| {
		<NomtValidationBackend as Backend<Blake2Hasher>>::record_proof_for_child_dirty_keys(
			&backend,
			&ChildInfo::new_default(b"child"),
			core::iter::once((b"account".as_slice(), DeltaKeyOp::Updated)),
			&mut None,
			StateVersion::V1,
		)
	})
	.is_err());
}

#[test]
fn child_storage_and_unknown_ranges_fail_closed() {
	let (proof, root) = single_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	let child = ChildInfo::new_default(b"child");
	assert!(<NomtValidationBackend as Backend<Blake2Hasher>>::child_storage(
		&backend, &child, b"key"
	)
	.is_err());
	assert!(<NomtValidationBackend as Backend<Blake2Hasher>>::next_storage_key(&backend, b"key")
		.is_err());
	assert!(std::panic::catch_unwind(|| {
		<NomtValidationBackend as Backend<Blake2Hasher>>::child_storage_root(
			&backend,
			&child,
			core::iter::empty(),
			StateVersion::V1,
		)
	})
	.is_err());
}

#[test]
fn proof_size_is_a_protocol_bound_without_collator_estimates() {
	use sp_trie::ProofSizeProvider;
	let (proof, root) = single_leaf();
	let backend = NomtValidationBackend::new(proof, root).unwrap();
	let provider = backend.proof_size_provider();
	for _ in 0..4 {
		assert_eq!(provider.estimate_encoded_size(), MAX_NOMT_PROOF_BYTES);
	}
}

#[test]
fn empty_state_proof_authenticates_absence_and_first_insertion() {
	let proof = compact(
		MultiProof { paths: vec![], sibling_chunks: vec![] },
		vec![(b"new account".to_vec(), None)],
	);
	assert!(NomtValidationBackend::new(proof.clone(), [1; 32]).is_err());
	let backend = NomtValidationBackend::new(proof, nomt_core::trie::TERMINATOR).unwrap();
	assert_eq!(backend.read_value(b"new account").unwrap(), None);
	assert_eq!(backend.read_value(b"other account").unwrap(), None);
	assert!(backend.read_value(b"").is_err());
	assert!(backend.proves_empty_prefix(b"prefix"));
	assert_eq!(
		backend
			.update_root([(b"new account".as_slice(), Some(b"value".as_slice()))].into_iter())
			.unwrap(),
		Blake3Hasher::hash_leaf(&leaf(b"new account", b"value")),
	);
}
