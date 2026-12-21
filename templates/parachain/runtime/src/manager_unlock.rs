//! Optional one-time Polkadot registrar message for a disposable demonstration chain.
//! No dispatchables and no general-purpose XCM sender.

use crate::{ParachainInfo, ParachainSystem, Runtime, System};
use alloc::{vec, vec::Vec};
use codec::Encode;
use polkadot_sdk::*;

use cumulus_pallet_parachain_system::{OnSystemEvent, RelayChainStateProof};
use cumulus_primitives_core::PersistedValidationData;
use frame_support::{traits::Get, weights::Weight};
pub use pallet::*;

#[frame_support::pallet]
pub mod pallet {
	use polkadot_sdk::*;

	use frame_support::pallet_prelude::*;

	#[pallet::pallet]
	pub struct Pallet<T>(_);

	#[pallet::config]
	pub trait Config: polkadot_sdk::frame_system::Config {}

	/// Genesis opt-in. Consumed even if queuing the message fails.
	#[pallet::storage]
	pub type Enabled<T: Config> = StorageValue<_, bool, ValueQuery>;

	#[pallet::genesis_config]
	#[derive(frame_support::DefaultNoBound)]
	pub struct GenesisConfig<T: Config> {
		pub enabled: bool,
		#[serde(skip)]
		pub _config: core::marker::PhantomData<T>,
	}

	#[pallet::genesis_build]
	impl<T: Config> BuildGenesisConfig for GenesisConfig<T> {
		fn build(&self) {
			if self.enabled {
				Enabled::<T>::put(true);
			}
		}
	}
}

impl Config for Runtime {}

/// Polkadot spec 2007002. Recheck relay metadata and dry-run these bytes before launch.
fn remove_lock_message(para_id: u32) -> Vec<u8> {
	use xcm::{v5::prelude::*, VersionedXcm};
	// Withdraw at most 0.01 DOT from the parachain sovereign account.
	let fees: Asset = (Here, 100_000_000u128).into();
	let call = (70u8, 4u8, para_id).encode();
	VersionedXcm::<()>::V5(Xcm(vec![
		WithdrawAsset(fees.clone().into()),
		BuyExecution { fees, weight_limit: Unlimited },
		Transact { origin_kind: OriginKind::Native, fallback_max_weight: None, call: call.into() },
		RefundSurplus,
		DepositAsset {
			assets: Wild(AllCounted(1)),
			beneficiary: Location::new(0, [Parachain(para_id)]),
		},
		ExpectTransactStatus(MaybeErrorCode::Success),
	]))
	.encode()
}

impl OnSystemEvent for Pallet<Runtime> {
	fn on_validation_data(_: &PersistedValidationData) {}
	fn on_validation_code_applied() {}

	fn on_relay_state_proof(_: &RelayChainStateProof) -> Weight {
		// The inherent has installed the current host configuration. Capacity one means
		// block one has already been included when block two is validated.
		let db = <Runtime as frame_system::Config>::DbWeight::get();
		if System::block_number() != 2 {
			return db.reads(1);
		}
		if !Enabled::<Runtime>::get() {
			return db.reads(2);
		}
		Enabled::<Runtime>::kill();
		let message = remove_lock_message(ParachainInfo::parachain_id().into());
		// Failure must neither stall the parachain nor trigger another spending attempt.
		// A successful enqueue emits ParachainSystem::UpwardMessageSent. The actual
		// execution result must be checked on the relay chain.
		let _ = ParachainSystem::send_upward_message(message);
		// Conservative demo allowance for encoding, queue storage, fee factor and events.
		db.reads_writes(12, 8)
			.saturating_add(Weight::from_parts(100_000_000, 64 * 1024))
	}
}
