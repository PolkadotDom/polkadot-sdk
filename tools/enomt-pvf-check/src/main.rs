//! Replay an exported real candidate in the SDK's PVF Wasm engine and mutate its proof.
//! This uses the production preparation/execution functions through their testing facade.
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
	let (blocks, proof) = original.into_inner();
	let canonical = ParachainBlockData::new(blocks.clone(), proof.clone()).encode();
	if run(&code, &params(&pvd, canonical.clone()))?.head_data.0 != expected_head {
		return Err("canonical reconstructed candidate changed head".into());
	}
	let number_key =
		[sp_core::twox_128(b"System").as_slice(), sp_core::twox_128(b"Number").as_slice()].concat();
	let CompactProof::Nomt(ref nomt) = proof else {
		return Err("candidate does not use NOMT proof".into());
	};
	if !nomt.values.iter().any(|(key, value)| key == &number_key && value.is_some()) {
		return Err("select a later candidate with a witnessed parent System::Number".into());
	}
	let mut cases: Vec<(&str, ValidationParams)> = Vec::new();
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
		cases
			.push((mode, params(&pvd, ParachainBlockData::new(blocks.clone(), modified).encode())));
	}
	let mut wrong_parent = params(&pvd, canonical.clone());
	let mut parent = Header::<u32, BlakeTwo256>::decode_all(&mut &pvd.parent_head.0[..])?;
	parent.state_root.as_bytes_mut()[0] ^= 1;
	wrong_parent.parent_head = HeadData(parent.encode());
	let mut relinked = blocks.clone();
	mutate_and_reseal(&mut relinked[0].header, |header| header.parent_hash = parent.hash())?;
	wrong_parent.block_data = BlockData(ParachainBlockData::new(relinked, proof.clone()).encode());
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
		params(&pvd, ParachainBlockData::new(bad_blocks, proof.clone()).encode()),
	));
	let mut truncated = canonical;
	truncated.pop();
	cases.push(("truncated witness", params(&pvd, truncated)));

	let mut evidence = serde_json::json!({"passed": false, "source": args[2], "candidate_hash": format!("{:#x}", blocks[0].header.hash()), "candidate_number": blocks[0].header.number, "checks": ["actual exported candidate validates", "validated head equals exported head", "canonical reconstruction validates"], "rejections": []});
	evidence["runtime_wasm_blake2_256"] =
		format!("{:#x}", sp_core::H256::from(sp_core::blake2_256(&code))).into();
	evidence["exported_pov_blake2_256"] =
		format!("{:#x}", sp_core::H256::from(sp_core::blake2_256(&exported))).into();
	for (label, input) in cases {
		match run(&code, &input) {
			Ok(_) => {
				std::fs::write(&args[3], serde_json::to_vec_pretty(&evidence)?)?;
				return Err(format!("PVF accepted {label}").into());
			},
			Err(error) => {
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
