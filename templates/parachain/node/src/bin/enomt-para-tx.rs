//! Local test transaction encoder. Uses only well-known development accounts.
//! Usage: enomt-para-tx GENESIS_HASH NONCE [VALUE] [invalid-signature]
use parachain_template_runtime as runtime;
use polkadot_sdk::*;
use sp_core::{Encode, Pair, H256};
use sp_keyring::Sr25519Keyring;

fn main() -> Result<(), Box<dyn std::error::Error>> {
	let args: Vec<String> = std::env::args().collect();
	if args.get(1).is_some_and(|s| s == "relay-head-key") {
		let id = 1000u32.to_le_bytes();
		let mut key = sp_crypto_hashing::twox_128(b"Paras").to_vec();
		key.extend_from_slice(&sp_crypto_hashing::twox_128(b"Heads"));
		key.extend_from_slice(&sp_crypto_hashing::twox_64(&id));
		key.extend_from_slice(&id);
		print!("0x");
		for byte in key {
			print!("{byte:02x}");
		}
		println!();
		return Ok(());
	}
	if args.get(1).is_some_and(|s| s == "account-key") {
		let account = if args.get(2).is_some_and(|s| s == "bob") {
			Sr25519Keyring::Bob.to_account_id()
		} else {
			Sr25519Keyring::Alice.to_account_id()
		};
		let mut key = sp_crypto_hashing::twox_128(b"System").to_vec();
		key.extend_from_slice(&sp_crypto_hashing::twox_128(b"Account"));
		key.extend_from_slice(&sp_crypto_hashing::blake2_128(account.as_ref()));
		key.extend_from_slice(account.as_ref());
		print!("0x");
		for byte in key {
			print!("{byte:02x}");
		}
		println!();
		return Ok(());
	}
	if args.len() < 3 {
		return Err("usage: enomt-para-tx GENESIS_HASH NONCE [VALUE] [invalid-signature]".into());
	}
	let genesis: H256 = args[1].parse()?;
	let nonce: u32 = args[2].parse()?;
	let value: u128 = args.get(3).map(|s| s.parse()).transpose()?.unwrap_or(runtime::UNIT);
	let sender = Sr25519Keyring::Alice.pair();
	let call: runtime::RuntimeCall =
		pallet_balances::Call::<runtime::Runtime>::transfer_keep_alive {
			dest: Sr25519Keyring::Bob.to_account_id().into(),
			value,
		}
		.into();
	let extra: runtime::TxExtension = (
		frame_system::AuthorizeCall::<runtime::Runtime>::new(),
		frame_system::CheckNonZeroSender::<runtime::Runtime>::new(),
		frame_system::CheckSpecVersion::<runtime::Runtime>::new(),
		frame_system::CheckTxVersion::<runtime::Runtime>::new(),
		frame_system::CheckGenesis::<runtime::Runtime>::new(),
		frame_system::CheckEra::<runtime::Runtime>::from(sp_runtime::generic::Era::immortal()),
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
				genesis,
				(),
				(),
				(),
				None,
			),
		);
	let mut signature = payload.using_encoded(|bytes| sender.sign(bytes));
	if args.get(4).is_some_and(|s| s == "invalid-signature") {
		signature.0[0] ^= 1;
	}
	let tx = runtime::UncheckedExtrinsic::new_signed(
		call,
		sp_runtime::AccountId32::from(sender.public()).into(),
		runtime::Signature::Sr25519(signature),
		extra,
	);
	print!("0x");
	for byte in tx.encode() {
		print!("{byte:02x}");
	}
	println!();
	Ok(())
}
