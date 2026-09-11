//! Local development-chain block encoder and adversarial replay fixture generator.
//! Input is one chain_getBlock result (SignedBlock JSON), without the RPC envelope.
//! `encode` and `encode-bad-root` print a SCALE block without its Aura seal, for
//! state_call Core_execute_block at the input block's parent. `hash` prints the
//! original sealed header hash. `resign-bad-root`
//! prints SignedBlock JSON with an incorrect state root and a valid Aura seal from
//! the original Alice/Bob development author, for an isolated import-blocks test.
use solochain_template_runtime::opaque::Block;
use sp_core::{sr25519, Encode, Pair};
use sp_keyring::Sr25519Keyring;
use sp_runtime::{
	generic::{DigestItem, SignedBlock},
	traits::Header,
};
use std::io::Read;

fn main() -> Result<(), Box<dyn std::error::Error>> {
	let args: Vec<_> = std::env::args().collect();
	if args.len() != 3
		|| !matches!(args[1].as_str(), "hash" | "encode" | "encode-bad-root" | "resign-bad-root")
	{
		return Err(
			"usage: enomt-solo-block hash|encode|encode-bad-root|resign-bad-root BLOCK_JSON".into()
		);
	}
	let mut bytes = Vec::new();
	std::fs::File::open(&args[2])?
		.take(32 * 1024 * 1024 + 1)
		.read_to_end(&mut bytes)?;
	if bytes.len() > 32 * 1024 * 1024 {
		return Err("block JSON exceeds fixture size limit".into());
	}
	let mut signed: SignedBlock<Block> = serde_json::from_slice(&bytes)?;
	if args[1] == "hash" {
		println!("{:#x}", signed.block.header.hash());
		return Ok(());
	}
	let seal = signed.block.header.digest_mut().pop().ok_or("missing Aura seal")?;
	let signature = match seal {
		DigestItem::Seal(engine, bytes) if engine == sp_consensus_aura::AURA_ENGINE_ID => {
			sr25519::Signature::try_from(bytes.as_slice())
				.map_err(|_| "invalid Aura seal length")?
		},
		_ => return Err("last digest item is not an Aura seal".into()),
	};
	let original_pre_hash = signed.block.header.hash();
	let author = if args[1] == "resign-bad-root" {
		Some(
			[Sr25519Keyring::Alice, Sr25519Keyring::Bob]
				.into_iter()
				.map(|key| key.pair())
				.find(|pair| {
					sr25519::Pair::verify(&signature, original_pre_hash.as_ref(), &pair.public())
				})
				.ok_or("original Aura seal was not signed by Alice or Bob")?,
		)
	} else {
		None
	};
	if args[1] != "encode" {
		signed.block.header.state_root.as_bytes_mut()[0] ^= 1;
	}
	if let Some(author) = author {
		let signature = author.sign(signed.block.header.hash().as_ref());
		signed
			.block
			.header
			.digest_mut()
			.push(DigestItem::Seal(sp_consensus_aura::AURA_ENGINE_ID, signature.encode()));
		// A justification belongs to the original header and must not mask execution failure.
		signed.justifications = None;
		println!("{}", serde_json::to_string(&signed)?);
	} else {
		print!("0x");
		for byte in signed.block.encode() {
			print!("{byte:02x}");
		}
		println!();
	}
	Ok(())
}
