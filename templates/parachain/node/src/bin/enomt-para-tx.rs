//! Transaction encoder for the local harness and the test token faucet.
//! faucet-account, faucet-sign and demo-sign read a disposable test seed from stdin.
use parachain_template_runtime as runtime;
use polkadot_sdk::*;
use sp_core::{crypto::Ss58Codec, sr25519, Encode, Pair, H256};
use sp_keyring::Sr25519Keyring;
use sp_runtime::generic::Era;
use std::io::Read;

type Error = Box<dyn std::error::Error>;

fn print_hex(bytes: &[u8]) {
	print!("0x");
	for byte in bytes {
		print!("{byte:02x}");
	}
	println!();
}

fn recipient(address: &str) -> Result<runtime::AccountId, Error> {
	let account = runtime::AccountId::from_ss58check(address)
		.map_err(|_| "expected a checksummed SS58 account")?;
	if account.to_ss58check_with_version(42u16.into()) != address ||
		account == runtime::AccountId::new([0; 32])
	{
		return Err("expected a nonzero SS58 account with prefix 42".into());
	}
	Ok(account)
}

fn faucet_pair(reader: impl Read) -> Result<sr25519::Pair, Error> {
	let mut input = String::new();
	reader.take(69).read_to_string(&mut input)?;
	let seed = input.trim_end_matches(['\r', '\n']);
	if input.len() > 68 || seed.len() != 66 || !seed.starts_with("0x") {
		return Err("expected a 32-byte hex seed on stdin".into());
	}
	let raw: H256 = seed.parse().map_err(|_| "invalid hex seed")?;
	if raw.is_zero() {
		return Err("invalid zero seed".into());
	}
	let sender = sr25519::Pair::from_seed(raw.as_fixed_bytes());
	if Sr25519Keyring::from_public(&sender.public()).is_some() {
		return Err("development faucet key refused".into());
	}
	Ok(sender)
}

fn main() -> Result<(), Error> {
	let args: Vec<String> = std::env::args().collect();
	if args.get(1).is_some_and(|s| s == "relay-head-key") {
		let id = args.get(2).map(|s| s.parse()).transpose()?.unwrap_or(1000u32).to_le_bytes();
		let mut key = sp_crypto_hashing::twox_128(b"Paras").to_vec();
		key.extend_from_slice(&sp_crypto_hashing::twox_128(b"Heads"));
		key.extend_from_slice(&sp_crypto_hashing::twox_64(&id));
		key.extend_from_slice(&id);
		print_hex(&key);
		return Ok(());
	}
	if args.get(1).is_some_and(|s| s == "account-key") {
		let account = match args.get(2).map(String::as_str) {
			None | Some("alice") => Sr25519Keyring::Alice.to_account_id(),
			Some("bob") => Sr25519Keyring::Bob.to_account_id(),
			Some(address) => recipient(address)?,
		};
		let mut key = sp_crypto_hashing::twox_128(b"System").to_vec();
		key.extend_from_slice(&sp_crypto_hashing::twox_128(b"Account"));
		key.extend_from_slice(&sp_crypto_hashing::blake2_128(account.as_ref()));
		key.extend_from_slice(account.as_ref());
		print_hex(&key);
		return Ok(());
	}
	if args.get(1).is_some_and(|s| s == "faucet-account") {
		let account = runtime::AccountId::from(faucet_pair(std::io::stdin())?.public());
		println!("{}", account.to_ss58check_with_version(42u16.into()));
		return Ok(());
	}
	if args.get(1).is_some_and(|s| s == "faucet-version") {
		println!(
			"{} {} {}",
			runtime::VERSION.spec_name,
			runtime::VERSION.spec_version,
			runtime::VERSION.transaction_version,
		);
		return Ok(());
	}
	if matches!(args.get(1).map(String::as_str), Some("faucet-sign" | "dev-sign" | "demo-sign")) {
		if args.len() != 8 {
			return Err(
				"expected GENESIS NONCE HEIGHT BLOCK_HASH SS58_RECIPIENT SS58_SENDER".into()
			);
		}
		let sender = if args[1] == "dev-sign" {
			Sr25519Keyring::Alice.pair()
		} else {
			faucet_pair(std::io::stdin())?
		};
		let dest = recipient(&args[6])?;
		let source = runtime::AccountId::from(sender.public());
		if dest == source || recipient(&args[7])? != source {
			return Err("invalid test sender or recipient".into());
		}
		// Keep the faucet amount fixed. A visitor can pay fees from the remaining 0.9 UNIT.
		let value = if args[1] == "demo-sign" { runtime::UNIT / 10 } else { runtime::UNIT };
		let tx = sign_transfer(
			&sender,
			dest,
			args[2].parse()?,
			args[3].parse()?,
			value,
			Some((args[4].parse()?, args[5].parse()?)),
			false,
		);
		print_hex(&tx.encode());
		return Ok(());
	}
	if args.len() < 3 {
		return Err("usage: enomt-para-tx GENESIS_HASH NONCE [VALUE] [invalid-signature]".into());
	}
	let genesis: H256 = args[1].parse()?;
	let nonce: u32 = args[2].parse()?;
	let value: u128 = args.get(3).map(|s| s.parse()).transpose()?.unwrap_or(runtime::UNIT);
	let tx = sign_transfer(
		&Sr25519Keyring::Alice.pair(),
		Sr25519Keyring::Bob.to_account_id(),
		genesis,
		nonce,
		value,
		None,
		args.get(4).is_some_and(|s| s == "invalid-signature"),
	);
	print_hex(&tx.encode());
	Ok(())
}

fn sign_transfer(
	sender: &sr25519::Pair,
	dest: runtime::AccountId,
	genesis: H256,
	nonce: u32,
	value: u128,
	checkpoint: Option<(u64, H256)>,
	invalid_signature: bool,
) -> runtime::UncheckedExtrinsic {
	let (era, block_hash) = match checkpoint {
		Some((height, hash)) => (Era::mortal(64, height), hash),
		None => (Era::immortal(), genesis),
	};
	let call: runtime::RuntimeCall =
		pallet_balances::Call::<runtime::Runtime>::transfer_keep_alive { dest: dest.into(), value }
			.into();
	let extra: runtime::TxExtension = (
		frame_system::AuthorizeCall::<runtime::Runtime>::new(),
		frame_system::CheckNonZeroSender::<runtime::Runtime>::new(),
		frame_system::CheckSpecVersion::<runtime::Runtime>::new(),
		frame_system::CheckTxVersion::<runtime::Runtime>::new(),
		frame_system::CheckGenesis::<runtime::Runtime>::new(),
		frame_system::CheckEra::<runtime::Runtime>::from(era),
		frame_system::CheckNonce::<runtime::Runtime>::from(nonce),
		frame_system::CheckWeight::<runtime::Runtime>::new(),
		pallet_transaction_payment::ChargeTransactionPayment::<runtime::Runtime>::from(0),
		frame_metadata_hash_extension::CheckMetadataHash::<runtime::Runtime>::new(false),
	);
	let payload =
		sp_runtime::generic::SignedPayload::<runtime::RuntimeCall, runtime::TxExtension>::from_raw(
			call.clone(),
			extra.clone(),
			(
				(),
				(),
				runtime::VERSION.spec_version,
				runtime::VERSION.transaction_version,
				genesis,
				block_hash,
				(),
				(),
				(),
				None,
			),
		);
	let mut signature = payload.using_encoded(|bytes| sender.sign(bytes));
	if invalid_signature {
		signature.0[0] ^= 1;
	}
	runtime::UncheckedExtrinsic::new_signed(
		call,
		sp_runtime::AccountId32::from(sender.public()).into(),
		runtime::Signature::Sr25519(signature),
		extra,
	)
}

#[cfg(test)]
mod tests {
	use super::*;

	#[test]
	fn only_canonical_nonzero_accounts_are_accepted() -> Result<(), Error> {
		let bob = Sr25519Keyring::Bob.to_account_id();
		assert_eq!(recipient(&bob.to_ss58check_with_version(42u16.into()))?, bob);
		assert!(recipient(&bob.to_ss58check_with_version(0u16.into())).is_err());
		assert!(recipient(&runtime::AccountId::new([0; 32]).to_string()).is_err());
		assert!(recipient("//Bob").is_err());
		Ok(())
	}

	#[test]
	fn faucet_signs_a_mortal_runtime_transfer() -> Result<(), Error> {
		assert!(faucet_pair(b"//Alice".as_slice()).is_err());
		assert!(faucet_pair(format!("0x{}", "00".repeat(32)).as_bytes()).is_err());
		let pair = faucet_pair(format!("0x{}\n", "2a".repeat(32)).as_bytes())?;
		let dest = Sr25519Keyring::Bob.to_account_id();
		let genesis = H256::repeat_byte(3);
		let checkpoint = H256::repeat_byte(4);
		let tx = sign_transfer(
			&pair,
			dest.clone(),
			genesis,
			7,
			runtime::UNIT,
			Some((93, checkpoint)),
			false,
		);
		let sp_runtime::generic::Preamble::Signed(address, signature, extra) = tx.preamble else {
			return Err("missing signed preamble".into());
		};
		assert_eq!(address, runtime::Address::Id(runtime::AccountId::from(pair.public())));
		let era = &extra.5;
		let nonce = &extra.6;
		assert_eq!(era.0, Era::mortal(64, 93));
		assert_eq!(nonce.0, 7);
		let expected: runtime::RuntimeCall =
			pallet_balances::Call::<runtime::Runtime>::transfer_keep_alive {
				dest: dest.into(),
				value: runtime::UNIT,
			}
			.into();
		assert_eq!(tx.function, expected);
		let runtime::Signature::Sr25519(signature) = signature else {
			return Err("missing sr25519 signature".into());
		};
		let implicit = (
			(),
			(),
			runtime::VERSION.spec_version,
			runtime::VERSION.transaction_version,
			genesis,
			checkpoint,
			(),
			(),
			(),
			None::<[u8; 32]>,
		);
		let payload = (expected, extra, implicit).encode();
		assert!(sr25519::Pair::verify(&signature, payload, &pair.public()));
		Ok(())
	}
}
