//! Authenticate a parachain head and current validation code hash in the **relay** trie.
//! Give just PARA_ID for the two storage keys. With ROOT and CODE_HASH, pass one hex
//! trie node per line on stdin and receive the verified, SCALE-wrapped HeadData.
//! ROOT must come from a separately trusted relay header.
use sp_core::{
	bytes::to_hex,
	crypto::{AccountId32, Ss58Codec},
	Blake2Hasher, Bytes, H256,
};
use sp_crypto_hashing::{blake2_128, twox_128, twox_64};
use std::io::Read;

type Error = Box<dyn std::error::Error>;
const MAX_INPUT: usize = 2 * 1024 * 1024;
const MAX_NODES: usize = 512;
const MAX_NODE_BYTES: usize = 128 * 1024;

fn account_key(address: &str) -> Result<Vec<u8>, Error> {
	let account = AccountId32::from_ss58check(address).map_err(|_| "invalid SS58 account")?;
	if account.to_ss58check_with_version(42u16.into()) != address {
		return Err("expected SS58 prefix 42".into());
	}
	let mut key = twox_128(b"System").to_vec();
	key.extend_from_slice(&twox_128(b"Account"));
	key.extend_from_slice(&blake2_128(account.as_ref()));
	key.extend_from_slice(account.as_ref());
	Ok(key)
}

fn storage_keys(id: u32) -> [Vec<u8>; 2] {
	let id = id.to_le_bytes();
	[b"Heads".as_slice(), b"CurrentCodeHash"].map(|field| {
		let mut key = twox_128(b"Paras").to_vec();
		key.extend_from_slice(&twox_128(field));
		key.extend_from_slice(&twox_64(&id));
		key.extend_from_slice(&id);
		key
	})
}

fn verify(
	input: impl Read,
	keys: &[Vec<u8>; 2],
	root: H256,
	code_hash: H256,
) -> Result<Vec<u8>, Error> {
	let mut text = String::new();
	input.take(MAX_INPUT as u64 + 1).read_to_string(&mut text)?;
	if text.len() > MAX_INPUT {
		return Err("relay proof exceeds byte limit".into());
	}
	let mut nodes = Vec::new();
	for line in text.lines() {
		if nodes.len() >= MAX_NODES || !(4..=2 + 2 * MAX_NODE_BYTES).contains(&line.len()) {
			return Err("invalid relay proof size".into());
		}
		let hex = line.strip_prefix("0x").ok_or("expected hex node")?;
		if hex.len() % 2 != 0 || !hex.bytes().all(|byte| byte.is_ascii_hexdigit()) {
			return Err("malformed relay trie node".into());
		}
		nodes.push(line.parse::<Bytes>().map_err(|_| "invalid relay node")?.0);
	}
	let trie = sp_trie::StorageProof::new_with_duplicate_nodes_check(nodes)
		.map_err(|_| "duplicate relay trie node")?;
	// The relay uses an ordinary Substrate trie. This verifier links neither the fork's
	// state-machine adapter nor the native e-NOMT database.
	let db = trie.into_memory_db::<Blake2Hasher>();
	let read = |key: &[u8]| {
		sp_trie::read_trie_value::<sp_trie::LayoutV1<Blake2Hasher>, _>(&db, &root, key, None, None)
			.map_err(|error| format!("invalid relay storage proof: {error:?}"))
	};
	let code = read(&keys[1])?.ok_or("missing validation code hash")?;
	if code.as_slice() != code_hash.as_bytes() {
		return Err("registered code differs from pinned validation code".into());
	}
	read(&keys[0])?.ok_or_else(|| "missing parachain head".into())
}

fn main() -> Result<(), Error> {
	let args: Vec<_> = std::env::args().collect();
	if args.len() == 3 && args[1] == "account-key" {
		println!("{}", to_hex(&account_key(&args[2])?, false));
		return Ok(());
	}
	if !matches!(args.len(), 2 | 4) {
		return Err(
			"usage: enomt-relay-proof PARA_ID [RELAY_STATE_ROOT VALIDATION_CODE_HASH]".into()
		);
	}
	let keys = storage_keys(args[1].parse()?);
	if args.len() == 2 {
		for key in keys {
			println!("{}", to_hex(&key, false));
		}
	} else {
		let head = verify(std::io::stdin(), &keys, args[2].parse()?, args[3].parse()?)?;
		println!("{}", to_hex(&head, false));
	}
	Ok(())
}

#[cfg(test)]
mod tests {
	use super::*;

	#[test]
	fn balances_key_binds_the_full_account() -> Result<(), Error> {
		let address = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY";
		let key = account_key(address)?;
		assert_eq!(key.len(), 80);
		assert_eq!(
			to_hex(&key[48..], false),
			"0xd43593c715fdd31c61141abd04a99fd6822c8558854ccde39a5684e7a56da27d"
		);
		assert!(account_key("alice").is_err());
		Ok(())
	}

	// rpc.polkadot.io and polkadot-rpc.n.dwellir.com returned identical Asset Hub proofs.
	// Relay block 34405840, 0x5666fdb9de309c0bee55e172b220ee29ca1a21b780b5d2cdcd7bfa92a2611ea3.
	#[test]
	fn authenticates_polkadot_asset_hub_head() -> Result<(), Error> {
		let proof = include_bytes!("fixtures/polkadot-34405840.proof");
		let root = "0x937245a05080020da73923ada6d56a9bbf3274e5b54dadc458e96cf49796f71f".parse()?;
		let code = "0x2a665e8eacaf8418d5dfdcc4548db54753b3e2dc4f8fc8d4ba5659c88eb90108".parse()?;
		let head = verify(proof.as_slice(), &storage_keys(1000), root, code)?;
		assert_eq!(
			to_hex(&sp_crypto_hashing::blake2_256(&head), false),
			"0xf766b8f6e75ff83125d616231ea91ec7d6e003ddab50c44847c2649d2ad8ac85"
		);
		Ok(())
	}

	// Public state_getReadProof from paseo-v2.rpc.turboflakes.io, Asset Hub (1000).
	// Relay block 2470391, 0xca5cb756cb2dfbb60079be5825a026a0c7bdf7e7b0db798cfaa1fad965faf465.
	// This exercises the standard relay trie only. Asset Hub is not the demo chain.
	const PROOF: &[u8] = include_bytes!("fixtures/paseo-2470391.proof");

	#[test]
	fn authenticates_real_relay_values_and_rejects_mismatches() -> Result<(), Error> {
		let root = "0x638f3fa04ebaf3fb357c1ae7d9c806b9c837de05b084db4d618acaa0370956b7".parse()?;
		let code = "0x2283196eb891e66d1caaa87b82e0becf61aecadca3d125ddff320c42533f8e7c".parse()?;
		let keys = storage_keys(1000);
		let head = verify(PROOF, &keys, root, code)?;
		assert_eq!(
			to_hex(&sp_crypto_hashing::blake2_256(&head), false),
			"0x6192affcec091d3a697b46ef69634d6a0eefed58618c995e0733a58c1ce1f125"
		);
		assert!(verify(PROOF, &keys, H256::zero(), code).is_err());
		assert!(verify(PROOF, &keys, root, H256::zero()).is_err());
		assert!(verify(PROOF, &storage_keys(2000), root, code).is_err());
		assert!(verify(&PROOF[..PROOF.len() / 2], &keys, root, code).is_err());
		assert!(verify([PROOF, PROOF].concat().as_slice(), &keys, root, code).is_err());
		Ok(())
	}
}
