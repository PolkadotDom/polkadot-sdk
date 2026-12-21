use crate::{
	AccountId, AuraConfig, AuraId, BalancesConfig, ParachainInfoConfig, RuntimeGenesisConfig,
};
use alloc::{vec, vec::Vec};
use frame_support::build_struct_json_patch;
use polkadot_sdk::*;
use serde_json::Value;
use sp_genesis_builder::PresetId;
use sp_keyring::Sr25519Keyring;

/// Parachain registered on the local relay chain.
#[docify::export_content]
pub const PARACHAIN_ID: u32 = 1000;

fn testnet_genesis() -> Value {
	let accounts: Vec<AccountId> =
		Sr25519Keyring::well_known().map(|key| key.to_account_id()).collect();
	let authorities: Vec<AuraId> = vec![Sr25519Keyring::Alice.public().into()];
	build_struct_json_patch!(RuntimeGenesisConfig {
		balances: BalancesConfig {
			balances: accounts
				.into_iter()
				.map(|account| (account, 1u128 << 60))
				.collect::<Vec<_>>()
		},
		parachain_info: ParachainInfoConfig { parachain_id: PARACHAIN_ID.into() },
		aura: AuraConfig { authorities },
	})
}

pub fn get_preset(id: &PresetId) -> Option<Vec<u8>> {
	match id.as_ref() {
		sp_genesis_builder::LOCAL_TESTNET_RUNTIME_PRESET |
		sp_genesis_builder::DEV_RUNTIME_PRESET => {
			Some(serde_json::to_vec(&testnet_genesis()).expect("preset is a JSON value; qed"))
		},
		_ => None,
	}
}
pub fn preset_names() -> Vec<PresetId> {
	vec![
		PresetId::from(sp_genesis_builder::DEV_RUNTIME_PRESET),
		PresetId::from(sp_genesis_builder::LOCAL_TESTNET_RUNTIME_PRESET),
	]
}
