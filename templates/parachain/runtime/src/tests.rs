//! Exercise the restricted runtime with authenticated relay queues.

use crate::{
	configs::SupportedCalls, Balances, Header, ParachainInfo, ParachainSystem, Runtime,
	RuntimeCall, RuntimeOrigin, System,
};
use codec::Encode;
use polkadot_sdk::*;

use cumulus_primitives_core::{
	relay_chain::HeadData, InboundDownwardMessage, InboundHrmpMessage, ParaId,
	PersistedValidationData,
};
use cumulus_primitives_parachain_inherent::{
	MessageQueueChain, ParachainInherentData, INHERENT_IDENTIFIER,
};
use cumulus_test_relay_sproof_builder::RelayStateSproofBuilder;
use frame_support::{
	assert_ok,
	inherent::{InherentData, ProvideInherent},
	traits::{BuildGenesisConfig, Contains, OnFinalize, OnInitialize},
};
use sp_runtime::traits::{Dispatchable, Header as HeaderT};

#[test]
fn registered_validation_requires_nomt_v1() {
	assert_eq!(ParachainSystem::nomt_proof_version(), 1);
}

/// Build a relay proof independently of the messages supplied by the collator.
fn exercise_inbound_queues(edit: impl FnOnce(&mut ParachainInherentData)) {
	sp_io::TestExternalities::default().execute_with(|| {
		let parent = Header::new(
			0,
			Default::default(),
			Default::default(),
			Default::default(),
			Default::default(),
		);
		System::initialize(&1, &parent.hash(), &Default::default());
		ParachainSystem::on_initialize(1);

		let sender = ParaId::from(2000);
		let downward = InboundDownwardMessage { sent_at: 2, msg: vec![1, 2, 3] };
		let horizontal = InboundHrmpMessage { sent_at: 3, data: vec![4, 5, 6] };
		let mut relay = RelayStateSproofBuilder {
			para_id: ParachainInfo::parachain_id(),
			included_para_head: Some(HeadData(parent.encode())),
			dmq_mqc_head: Some(MessageQueueChain::default().extend_downward(&downward).head()),
			..Default::default()
		};
		relay.upsert_inbound_channel(sender).mqc_head =
			Some(MessageQueueChain::default().extend_hrmp(&horizontal).head());
		let (relay_parent_storage_root, relay_chain_state) = relay.into_state_root_and_proof();
		let mut data = ParachainInherentData {
			validation_data: PersistedValidationData {
				relay_parent_number: 4,
				relay_parent_storage_root,
				..Default::default()
			},
			relay_chain_state,
			downward_messages: vec![downward],
			horizontal_messages: [(sender, vec![horizontal])].into(),
			relay_parent_descendants: vec![],
			collator_peer_id: None,
		};
		edit(&mut data);

		let mut inherent = InherentData::default();
		assert_ok!(inherent.put_data(INHERENT_IDENTIFIER, &data));
		let call = ParachainSystem::create_inherent(&inherent)
			.expect("the fixture provides parachain inherent data; qed");
		assert_ok!(RuntimeCall::ParachainSystem(call).dispatch(RuntimeOrigin::none()));
		ParachainSystem::on_finalize(1);

		let info = ParachainSystem::collect_collation_info(&System::finalize());
		assert_eq!(info.processed_downward_messages, 1);
		assert_eq!(info.hrmp_watermark, 3);
		assert!(info.horizontal_messages.is_empty());
		assert_eq!(Balances::total_issuance(), 0);
	});
}

#[test]
fn authenticated_messages_advance_both_queues_without_xcm_execution() {
	exercise_inbound_queues(|_| {});
}

#[test]
#[should_panic(expected = "DMQ head mismatch")]
fn altered_downward_message_still_invalidates_the_block() {
	exercise_inbound_queues(|data| data.downward_messages[0].msg.push(0));
}

#[test]
#[should_panic(expected = "HRMP head mismatch")]
fn missing_horizontal_message_still_invalidates_the_block() {
	exercise_inbound_queues(|data| data.horizontal_messages.clear());
}

#[test]
fn public_calls_remain_restricted_to_supported_storage_operations() {
	assert!(SupportedCalls::contains(&RuntimeCall::System(frame_system::Call::remark {
		remark: vec![1],
	})));
	assert!(SupportedCalls::contains(&RuntimeCall::Balances(
		pallet_balances::Call::transfer_keep_alive {
			dest: crate::Address::Id([1; 32].into()),
			value: crate::UNIT,
		}
	)));
	assert!(!SupportedCalls::contains(&RuntimeCall::System(frame_system::Call::set_code {
		code: vec![],
	})));
	assert!(!SupportedCalls::contains(&RuntimeCall::ParachainSystem(
		cumulus_pallet_parachain_system::Call::sudo_send_upward_message { message: vec![] }
	)));
}

/// Dispatch the actual validation-data inherent, including fresh host configuration.
fn check_manager_unlock(enabled: bool, too_small: bool) {
	use crate::manager_unlock::{Enabled, GenesisConfig};
	use cumulus_pallet_parachain_system::parachain_inherent::{
		BasicParachainInherentData, InboundMessagesData,
	};
	use hex_literal::hex;

	// Polkadot spec 2007002 vector for para 2034, also checked by the external dry run.
	let expected = hex!(
		"051800040000000284d717130000000284d71700060000184604f2070000140d010204000100c91f2000"
	);
	sp_io::TestExternalities::default().execute_with(|| {
		let mut config = GenesisConfig::<Runtime>::default();
		assert!(!config.enabled);
		config.enabled = enabled;
		config.build();
		assert_eq!(Enabled::<Runtime>::exists(), enabled);
		let para_id = ParaId::from(2034);
		crate::ParachainInfoConfig { parachain_id: para_id, ..Default::default() }.build();

		let mut parent = Header::new(
			0,
			Default::default(),
			Default::default(),
			Default::default(),
			Default::default(),
		);
		for block in 1..=3 {
			System::initialize(&block, &parent.hash(), &Default::default());
			ParachainSystem::on_initialize(block);
			let slot = u64::from(block);
			pallet_aura::CurrentSlot::<Runtime>::put(sp_consensus_aura::Slot::from(slot));
			let mut relay = RelayStateSproofBuilder {
				para_id,
				current_slot: slot.into(),
				included_para_head: Some(HeadData(parent.encode())),
				..Default::default()
			};
			if too_small && block == 2 {
				relay.host_config.max_upward_message_size = 1;
			}
			let (relay_parent_storage_root, relay_chain_state) = relay.into_state_root_and_proof();
			let data = BasicParachainInherentData {
				validation_data: PersistedValidationData {
					relay_parent_number: block,
					relay_parent_storage_root,
					..Default::default()
				},
				relay_chain_state,
				relay_parent_descendants: vec![],
				collator_peer_id: None,
			};
			assert_ok!(ParachainSystem::set_validation_data(
				RuntimeOrigin::none(),
				data,
				InboundMessagesData::new(Default::default(), Default::default()),
			));
			ParachainSystem::on_finalize(block);
			parent = System::finalize();
			let info = ParachainSystem::collect_collation_info(&parent);
			if block == 2 && enabled && !too_small {
				assert_eq!(info.upward_messages, vec![expected.to_vec()]);
			} else {
				assert!(info.upward_messages.is_empty());
			}
			assert_eq!(Enabled::<Runtime>::exists(), enabled && block == 1);
		}
	});
}

#[test]
fn manager_unlock_is_off_by_default() {
	check_manager_unlock(false, false);
}

#[test]
fn opted_in_manager_unlock_sends_exactly_one_self_scoped_message_in_block_two() {
	check_manager_unlock(true, false);
}

#[test]
fn manager_unlock_queue_failure_does_not_halt_or_retry() {
	check_manager_unlock(true, true);
}
