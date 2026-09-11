//! Offline point-proof checker for this chain's native e-NOMT RPC witness.
//! A trusted/finalized header root must be supplied separately from the witness.
use nomt_core::{
	hasher::{Blake3Hasher, ValueHasher},
	witness::Witness,
};
use std::io::Read;

fn hex(s: &str) -> Result<Vec<u8>, Box<dyn std::error::Error>> {
	let s = s.strip_prefix("0x").unwrap_or(s);
	if s.len() % 2 != 0 || !s.is_ascii() {
		return Err("invalid hex".into());
	}
	(0..s.len())
		.step_by(2)
		.map(|i| u8::from_str_radix(&s[i..i + 2], 16).map_err(Into::into))
		.collect()
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
	let args: Vec<_> = std::env::args().collect();
	if args.len() != 5 {
		return Err("usage: enomt-solo-proof ROOT KEY VALUE_OR_absent WITNESS_JSON".into());
	}
	let root: [u8; 32] = hex(&args[1])?.try_into().map_err(|_| "root must be 32 bytes")?;
	let key = hex(&args[2])?;
	if key.is_empty() || key.len() > 1024 {
		return Err("key must contain 1..=1024 bytes".into());
	}
	let expected =
		if args[3] == "absent" { None } else { Some(Blake3Hasher::hash_value(&hex(&args[3])?)) };
	let mut bytes = Vec::new();
	std::fs::File::open(&args[4])?
		.take(16 * 1024 * 1024 + 1)
		.read_to_end(&mut bytes)?;
	if bytes.len() > 16 * 1024 * 1024 {
		return Err("witness exceeds verifier size limit".into());
	}
	let witness: Witness = serde_json::from_slice(&bytes)?;
	if witness.path_proofs.len() > 4096
		|| witness.operations.reads.len() > 4096
		|| !witness.operations.writes.is_empty()
	{
		return Err("not a bounded point-read witness".into());
	}
	let mut matching = witness.operations.reads.iter().filter(|read| read.key == key);
	let read = matching.next().ok_or("requested key is not witnessed")?;
	if matching.next().is_some() || read.value != expected {
		return Err("read mismatch or duplicate".into());
	}
	let path = witness.path_proofs.get(read.path_index as usize).ok_or("invalid path index")?;
	// TriePosition is decoded from untrusted JSON; its convenience path() slices
	// by depth and must not be called before checking the backing buffer bounds.
	if path.path.depth() > 8192
		|| path.path.raw_path().len() > 1024
		|| usize::from(path.path.depth()) > path.path.raw_path().len() * 8
	{
		return Err("invalid witness path position".into());
	}
	let verified = path
		.inner
		.verify::<Blake3Hasher>(&path.path.path(), root)
		.map_err(|e| format!("invalid root/path proof: {e:?}"))?;
	let confirmed = match expected {
		Some(value_hash) => verified.confirm_value::<Blake3Hasher>(&key, value_hash),
		None => verified.confirm_nonexistence(&key),
	}
	.map_err(|e| format!("unproven key: {e:?}"))?;
	if !confirmed {
		return Err("proof does not establish the requested value/absence".into());
	}
	println!("verified");
	Ok(())
}
