//! Replay an exported real candidate in the SDK's PVF Wasm engine and mutate its proof.
//! This uses the production preparation/execution functions through their testing facade.
//!
//! Usage: `enomt-pvf-check RUNTIME_WASM EXPORTED_POV RESULT_JSON`.
//! The twelve negative cases include a trie proof substituted for the e-NOMT witness
//! and a missing, corrupt, or duplicate Aura seal. A successful run must first validate
//! the actual candidate and its canonical reconstruction, then reject every mutation with
//! a Wasm unreachable trap. Preparation errors, timeouts and malformed outputs do not pass.
//! This expectation does not revise archived eight-case qualification results.
//!
//! Inputs use the legacy/V2 candidate validation parameters supported by the restricted
//! runtime. V3 scheduling proofs are rejected explicitly: the PoV+PVD export does not
//! supply the authenticated ValidationParamsExtension required to replay a V3 candidate.
use codec::{Decode, DecodeAll, Encode};
use cumulus_primitives_core::ParachainBlockData;
use polkadot_node_primitives::PoV;
use polkadot_parachain_primitives::primitives::{
	BlockData, HeadData, ValidationParams, ValidationResult,
};
use polkadot_primitives::PersistedValidationData;
use sp_core::{sr25519, Pair};
use sp_keyring::Sr25519Keyring;
use sp_runtime::{
	generic::{Block, DigestItem, Header},
	traits::{BlakeTwo256, Header as HeaderT},
	OpaqueExtrinsic,
};
use sp_state_machine::CompactProof;
use std::{io::Read, path::Path};

type ParaBlock = Block<Header<u32, BlakeTwo256>, OpaqueExtrinsic>;
const EXPECTED_REJECTIONS: usize = 12;

#[derive(Clone, Copy)]
enum SealMutation {
	Missing,
	Corrupt,
	Duplicate,
}

/// Change only seal digests. The pre-seal header, extrinsics and proof stay identical.
fn mutate_aura_seal(
	header: &mut Header<u32, BlakeTwo256>,
	mutation: SealMutation,
) -> Result<(), Box<dyn std::error::Error>> {
	let indexes: Vec<_> = header
		.digest()
		.logs
		.iter()
		.enumerate()
		.filter_map(|(index, digest)| {
			matches!(digest, DigestItem::Seal(engine, _) if *engine == sp_consensus_aura::AURA_ENGINE_ID)
			.then_some(index)
		})
		.collect();
	if indexes.len() != 1 {
		return Err("expected exactly one original Aura seal".into());
	}
	let index = indexes[0];
	let logs = &mut header.digest_mut().logs;
	match mutation {
		SealMutation::Missing => {
			logs.remove(index);
		},
		SealMutation::Corrupt => {
			let DigestItem::Seal(_, signature) = &mut logs[index] else { unreachable!() };
			if signature.len() != 64 {
				return Err("expected a 64-byte Aura signature".into());
			}
			signature[0] ^= 1;
		},
		SealMutation::Duplicate => logs.push(logs[index].clone()),
	}
	Ok(())
}

fn is_expected_rejection(error: &str) -> bool {
	// The testing facade erases the executor error type. Match its exact trap prefix,
	// not arbitrary errors or text from a later backtrace line.
	error.starts_with(
		"Execution aborted due to trap: wasm trap: wasm `unreachable` instruction executed",
	)
}

fn bounded_file(path: &str, max: u64) -> Result<Vec<u8>, Box<dyn std::error::Error>> {
	let mut bytes = Vec::new();
	std::fs::File::open(path)?.take(max + 1).read_to_end(&mut bytes)?;
	if bytes.len() as u64 > max {
		return Err("input exceeds file size limit".into());
	}
	Ok(bytes)
}

fn params(pvd: &PersistedValidationData, data: Vec<u8>) -> ValidationParams {
	ValidationParams {
		parent_head: pvd.parent_head.clone(),
		block_data: BlockData(data),
		relay_parent_number: pvd.relay_parent_number,
		relay_parent_storage_root: pvd.relay_parent_storage_root,
	}
}

fn run(code: &[u8], input: &ValidationParams) -> Result<ValidationResult, String> {
	let output = polkadot_node_core_pvf::testing::validate_candidate(code, &input.encode())
		.map_err(|error| error.to_string())?;
	ValidationResult::decode_all(&mut &output[..]).map_err(|error| error.to_string())
}

fn mutate_and_reseal(
	header: &mut Header<u32, BlakeTwo256>,
	mutate: impl FnOnce(&mut Header<u32, BlakeTwo256>),
) -> Result<(), Box<dyn std::error::Error>> {
	let seal = header.digest_mut().pop().ok_or("missing Aura seal")?;
	let signature = match seal {
		DigestItem::Seal(engine, bytes) if engine == sp_consensus_aura::AURA_ENGINE_ID => {
			sr25519::Signature::try_from(bytes.as_slice()).map_err(|_| "invalid Aura signature")?
		},
		_ => return Err("last digest is not Aura seal".into()),
	};
	let author = [Sr25519Keyring::Alice, Sr25519Keyring::Bob]
		.into_iter()
		.map(|key| key.pair())
		.find(|pair| sr25519::Pair::verify(&signature, header.hash().as_ref(), &pair.public()))
		.ok_or("candidate author is not a known development identity")?;
	mutate(header);
	let replacement_seal = author.sign(header.hash().as_ref()).encode();
	header
		.digest_mut()
		.push(DigestItem::Seal(sp_consensus_aura::AURA_ENGINE_ID, replacement_seal));
	Ok(())
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
	let args: Vec<_> = std::env::args().collect();
	if args.len() != 4 {
		return Err("usage: enomt-pvf-check RUNTIME_WASM EXPORTED_POV RESULT_JSON".into());
	}
	if Path::new(&args[3]).exists() {
		return Err("result file already exists".into());
	}
	let code = bounded_file(&args[1], 10 * 1024 * 1024)?;
	let exported = bounded_file(&args[2], 40 * 1024 * 1024)?;
	let mut input = &exported[..];
	let pov = PoV::decode(&mut input)?;
	let pvd = PersistedValidationData::decode_all(&mut input)?;
	let data = sp_maybe_compressed_blob::decompress(&pov.block_data.0, 40 * 1024 * 1024)?;
	let original = ParachainBlockData::<ParaBlock>::decode_all(&mut &data[..])?;
	if original.lifts().is_some() {
		return Err("speculative messaging is unsupported by this replay format".into());
	}
	if original.scheduling_proof().is_some() {
		return Err(
			"V3 candidate replay requires scheduling validation parameters absent from this export"
				.into(),
		);
	}
	if original.blocks().len() != 1 {
		return Err("expected exactly one block in candidate".into());
	}
	let expected_head = original.blocks()[0].header.encode();
	let baseline = params(&pvd, data.to_vec());
	let result =
		run(&code, &baseline).map_err(|error| format!("valid candidate failed: {error}"))?;
	if result.head_data.0 != expected_head {
		return Err("validated head differs from exported header".into());
	}
	println!("PASS actual exported candidate validates in PVF Wasm engine");

	// Verify the canonical reconstruction before using it for individual mutations.
	let (blocks, proof, _) = original.into_inner();
	let canonical = ParachainBlockData::new(blocks.clone(), proof.clone(), None).encode();
	if run(&code, &params(&pvd, canonical.clone()))?.head_data.0 != expected_head {
		return Err("canonical reconstructed candidate changed head".into());
	}
	let number_key = [
		sp_crypto_hashing::twox_128(b"System").as_slice(),
		sp_crypto_hashing::twox_128(b"Number").as_slice(),
	]
	.concat();
	let CompactProof::Nomt(ref nomt) = proof else {
		return Err("candidate does not use NOMT proof".into());
	};
	if !nomt.values.iter().any(|(key, value)| key == &number_key && value.is_some()) {
		return Err("select a later candidate with a witnessed parent System::Number".into());
	}
	let mut cases: Vec<(&str, ValidationParams)> = Vec::new();
	let trie = CompactProof::Trie(sp_trie::CompactProof { encoded_nodes: Vec::new() });
	cases.push((
		"trie proof substituted for NOMT witness",
		params(&pvd, ParachainBlockData::new(blocks.clone(), trie, None).encode()),
	));
	for mode in
		["omitted present value", "false absence", "forged value", "unsupported proof version"]
	{
		let mut modified = proof.clone();
		let CompactProof::Nomt(ref mut witness) = modified else { unreachable!() };
		match mode {
			"omitted present value" => witness.values.retain(|(key, _)| key != &number_key),
			"false absence" => {
				witness.values.iter_mut().find(|(key, _)| key == &number_key).unwrap().1 = None
			},
			"forged value" => {
				witness
					.values
					.iter_mut()
					.find(|(key, _)| key == &number_key)
					.unwrap()
					.1
					.as_mut()
					.unwrap()[0] ^= 1
			},
			_ => witness.version = 255,
		}
		cases.push((
			mode,
			params(&pvd, ParachainBlockData::new(blocks.clone(), modified, None).encode()),
		));
	}
	let mut wrong_parent = params(&pvd, canonical.clone());
	let mut parent = Header::<u32, BlakeTwo256>::decode_all(&mut &pvd.parent_head.0[..])?;
	parent.state_root.as_bytes_mut()[0] ^= 1;
	wrong_parent.parent_head = HeadData(parent.encode());
	let mut relinked = blocks.clone();
	mutate_and_reseal(&mut relinked[0].header, |header| header.parent_hash = parent.hash())?;
	wrong_parent.block_data =
		BlockData(ParachainBlockData::new(relinked, proof.clone(), None).encode());
	cases.push(("wrong parent state root with valid linkage and Aura seal", wrong_parent));

	let mut wrong_relay = params(&pvd, canonical.clone());
	wrong_relay.relay_parent_storage_root.as_bytes_mut()[0] ^= 1;
	cases.push(("wrong relay storage root", wrong_relay));

	let mut bad_blocks = blocks.clone();
	mutate_and_reseal(&mut bad_blocks[0].header, |header| {
		header.state_root.as_bytes_mut()[0] ^= 1
	})?;
	cases.push((
		"forged post-state root with valid Aura seal",
		params(&pvd, ParachainBlockData::new(bad_blocks, proof.clone(), None).encode()),
	));
	let mut truncated = canonical;
	truncated.pop();
	cases.push(("truncated witness", params(&pvd, truncated)));

	for (label, mutation) in [
		("missing Aura seal", SealMutation::Missing),
		("corrupt Aura signature", SealMutation::Corrupt),
		("duplicate Aura seal", SealMutation::Duplicate),
	] {
		let mut modified_blocks = blocks.clone();
		mutate_aura_seal(&mut modified_blocks[0].header, mutation)?;
		cases.push((
			label,
			params(&pvd, ParachainBlockData::new(modified_blocks, proof.clone(), None).encode()),
		));
	}
	assert_eq!(cases.len(), EXPECTED_REJECTIONS);

	let mut evidence = serde_json::json!({"passed": false, "source": args[2], "candidate_hash": format!("{:#x}", blocks[0].header.hash()), "candidate_number": blocks[0].header.number, "checks": ["actual exported candidate validates", "validated head equals exported head", "canonical reconstruction validates"], "rejections": []});
	evidence["runtime_wasm_blake2_256"] =
		format!("{:#x}", sp_core::H256::from(sp_crypto_hashing::blake2_256(&code))).into();
	evidence["exported_pov_blake2_256"] =
		format!("{:#x}", sp_core::H256::from(sp_crypto_hashing::blake2_256(&exported))).into();
	evidence["expected_rejections"] = EXPECTED_REJECTIONS.into();
	evidence["candidate_descriptor_scope"] = "legacy/V2".into();
	for (label, input) in cases {
		match run(&code, &input) {
			Ok(_) => {
				std::fs::write(&args[3], serde_json::to_vec_pretty(&evidence)?)?;
				return Err(format!("PVF accepted {label}").into());
			},
			Err(error) => {
				if !is_expected_rejection(&error) {
					evidence["unexpected_failure"] = serde_json::json!({
						"case": label, "error": error.chars().take(1600).collect::<String>(),
					});
					std::fs::write(&args[3], serde_json::to_vec_pretty(&evidence)?)?;
					return Err(format!(
						"PVF did not reach the expected Wasm rejection for {label}: {error}"
					)
					.into());
				}
				println!("PASS PVF rejects {label}");
				evidence["rejections"].as_array_mut().unwrap().push(
					serde_json::json!({"case": label, "error": error.chars().take(1600).collect::<String>()}),
				);
			},
		}
	}
	evidence["passed"] = true.into();
	std::fs::write(&args[3], serde_json::to_vec_pretty(&evidence)?)?;
	println!("Evidence: {}", args[3]);
	Ok(())
}

#[cfg(test)]
mod tests {
	use super::*;

	fn sealed_header() -> Header<u32, BlakeTwo256> {
		let mut header = Header::<u32, BlakeTwo256>::new(
			1,
			Default::default(),
			Default::default(),
			Default::default(),
			Default::default(),
		);
		header
			.digest_mut()
			.push(DigestItem::PreRuntime(sp_consensus_aura::AURA_ENGINE_ID, 1u64.encode()));
		let seal = Sr25519Keyring::Alice.pair().sign(header.hash().as_ref()).encode();
		header
			.digest_mut()
			.push(DigestItem::Seal(sp_consensus_aura::AURA_ENGINE_ID, seal));
		header
	}

	#[test]
	fn seal_mutations_preserve_preseal_header_and_invalidate_only_seal_shape_or_signature() {
		let original = sealed_header();
		let mut preseal = original.clone();
		preseal.digest_mut().pop();
		for mutation in [SealMutation::Missing, SealMutation::Corrupt, SealMutation::Duplicate] {
			let mut header = original.clone();
			mutate_aura_seal(&mut header, mutation).unwrap();
			let mut seals = Vec::new();
			header.digest_mut().logs.retain(|digest| {
				if let DigestItem::Seal(engine, bytes) = digest {
					if *engine == sp_consensus_aura::AURA_ENGINE_ID {
						seals.push(bytes.clone());
						return false;
					}
				}
				true
			});
			assert_eq!(header, preseal);
			match mutation {
				SealMutation::Missing => assert!(seals.is_empty()),
				SealMutation::Duplicate => {
					assert_eq!(seals.len(), 2);
					assert_eq!(seals[0], seals[1]);
				},
				SealMutation::Corrupt => {
					assert_eq!(seals.len(), 1);
					let signature = sr25519::Signature::try_from(seals[0].as_slice()).unwrap();
					assert!(!sr25519::Pair::verify(
						&signature,
						header.hash().as_ref(),
						&Sr25519Keyring::Alice.pair().public()
					));
				},
			}
		}
	}

	#[test]
	fn root_mutation_is_resealed_with_valid_development_authority() {
		let mut header = sealed_header();
		let old_root = header.state_root;
		mutate_and_reseal(&mut header, |h| h.state_root.as_bytes_mut()[0] ^= 1).unwrap();
		assert_ne!(header.state_root, old_root);
		let DigestItem::Seal(_, bytes) = header.digest_mut().pop().unwrap() else {
			panic!("missing seal")
		};
		let signature = sr25519::Signature::try_from(bytes.as_slice()).unwrap();
		assert!(sr25519::Pair::verify(
			&signature,
			header.hash().as_ref(),
			&Sr25519Keyring::Alice.pair().public()
		));
	}

	#[test]
	fn infrastructure_errors_do_not_count_as_invalid_candidates() {
		assert!(is_expected_rejection("Execution aborted due to trap: wasm trap: wasm `unreachable` instruction executed\nWASM backtrace:"));
		for error in ["preparation failed", "execution timed out", "malformed output", "wasm trap: out of fuel", "error\nExecution aborted due to trap: wasm trap: wasm `unreachable` instruction executed"] {
			assert!(!is_expected_rejection(error));
		}
	}
}
