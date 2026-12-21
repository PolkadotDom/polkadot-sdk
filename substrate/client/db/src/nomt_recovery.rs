//! Durable redo protocol joining NOMT state and ParityDB block metadata.
//!
//! The NOMT metadata adapter commits synchronously. An intent must reach its WAL
//! before NOMT changes. Removing the intent and publishing metadata is one atomic
//! metadata transaction. Recovery is consequently either replay-from-old-root or
//! publish-at-new-root; any other root is corruption and is rejected.

use crate::{columns, Database, DbHash};
use codec::{Decode, Encode};
use nomt::{hasher::Blake3Hasher, KeyReadWrite, Nomt, SessionParams, WitnessMode};
use sp_database::{Change, Transaction};

pub(crate) const INTENT_KEY: &[u8] = b"enomt:commit-intent:v1";
const ROOT_KEY: &[u8] = b"enomt:committed-root:v1";

#[derive(Encode, Decode)]
enum MetadataChange {
	Set(u32, Vec<u8>, Vec<u8>),
	Remove(u32, Vec<u8>),
	Store(u32, DbHash, Vec<u8>),
	Reference(u32, DbHash),
	Release(u32, DbHash),
}

#[derive(Encode, Decode)]
struct Intent {
	old_root: [u8; 32],
	new_root: [u8; 32],
	state: Vec<(Vec<u8>, Option<Vec<u8>>)>,
	metadata: Vec<MetadataChange>,
}

fn failure(message: impl ToString) -> sp_blockchain::Error {
	sp_blockchain::Error::Backend(format!("NOMT recovery: {}", message.to_string()))
}

pub(crate) fn pending(db: &dyn Database<DbHash>) -> bool {
	db.contains(columns::META, INTENT_KEY)
}

pub(crate) fn prepare(
	db: &dyn Database<DbHash>,
	nomt: &Nomt<Blake3Hasher>,
	overlay: &nomt::Overlay,
	transaction: &mut Transaction<DbHash>,
) -> sp_blockchain::Result<()> {
	if pending(db) {
		return Err(failure("unfinished commit; restart required"));
	}
	let new_root = overlay.root().into_inner();
	transaction.set(columns::META, ROOT_KEY, &new_root);
	let metadata = transaction
		.kvdb_changes
		.iter()
		.map(|change| match change {
			Change::Set(c, k, v) => MetadataChange::Set(*c, k.clone(), v.clone()),
			Change::Remove(c, k) => MetadataChange::Remove(*c, k.clone()),
			Change::Store(c, k, v) => MetadataChange::Store(*c, *k, v.clone()),
			Change::Reference(c, k) => MetadataChange::Reference(*c, *k),
			Change::Release(c, k) => MetadataChange::Release(*c, *k),
		})
		.collect();
	let intent =
		Intent { old_root: nomt.root().into_inner(), new_root, state: overlay.changes(), metadata };
	let mut journal = Transaction::new();
	journal.set(columns::META, INTENT_KEY, &intent.encode());
	db.commit(journal)?;
	transaction.remove(columns::META, INTENT_KEY);
	Ok(())
}

pub(crate) fn recover(
	db: &dyn Database<DbHash>,
	nomt: &Nomt<Blake3Hasher>,
) -> sp_blockchain::Result<()> {
	if let Some(bytes) = db.get(columns::META, INTENT_KEY) {
		let mut input = bytes.as_slice();
		let intent = Intent::decode(&mut input).map_err(failure)?;
		if !input.is_empty() {
			return Err(failure("trailing intent bytes"));
		}
		let actual = nomt.root().into_inner();
		if actual != intent.new_root {
			if actual != intent.old_root {
				return Err(failure("intent root does not match state store"));
			}
			let session =
				nomt.begin_session(SessionParams::default().witness_mode(WitnessMode::disabled()));
			let mut changes: Vec<_> = intent
				.state
				.into_iter()
				.map(|(key, value)| (key, KeyReadWrite::Write(value)))
				.collect();
			changes.sort_by(|a, b| a.0.cmp(&b.0));
			let finished = session.finish(changes).map_err(failure)?;
			if finished.root().into_inner() != intent.new_root {
				return Err(failure("replayed state does not match committed target root"));
			}
			finished.commit(nomt).map_err(failure)?;
		}
		let mut transaction = Transaction::new();
		for change in intent.metadata {
			transaction.kvdb_changes.push(match change {
				MetadataChange::Set(c, k, v) => Change::Set(c, k, v),
				MetadataChange::Remove(c, k) => Change::Remove(c, k),
				MetadataChange::Store(c, k, v) => Change::Store(c, k, v),
				MetadataChange::Reference(c, k) => Change::Reference(c, k),
				MetadataChange::Release(c, k) => Change::Release(c, k),
			});
		}
		transaction.remove(columns::META, INTENT_KEY);
		db.commit(transaction)?;
	}
	match db.get(columns::META, ROOT_KEY) {
		Some(root) if root.as_slice() == nomt.root().into_inner().as_slice() => Ok(()),
		None if nomt.is_empty() => Ok(()),
		_ => Err(failure("metadata/state root mismatch; refusing to open")),
	}
}

#[cfg(test)]
mod tests {
	use super::*;
	fn open(path: &std::path::Path) -> (std::sync::Arc<dyn Database<DbHash>>, Nomt<Blake3Hasher>) {
		let db =
			crate::parity_db::open_nomt(&path.join("meta"), crate::utils::DatabaseType::Full, true)
				.unwrap();
		let mut options = nomt::Options::new();
		options.path(path.join("nomt"));
		options.hashtable_buckets(1_024);
		(db, Nomt::open(options).unwrap())
	}
	fn update(nomt: &Nomt<Blake3Hasher>, key: &[u8]) -> nomt::Overlay {
		nomt.begin_session(SessionParams::default().witness_mode(WitnessMode::disabled()))
			.finish(vec![(key.to_vec(), KeyReadWrite::Write(Some(b"value".to_vec())))])
			.unwrap()
			.into_overlay()
	}

	#[test]
	fn nomt_rejects_trie_state_sync_and_still_imports_blocks() -> sp_blockchain::Result<()> {
		use crate::{
			tests::{insert_header, Block},
			utils::OpenDb,
			Backend, BlocksPruning, DatabaseSettings, DatabaseSource, PruningMode,
		};
		use sc_client_api::{Backend as _, BlockImportOperation as _};
		use std::sync::Arc;

		let dir = tempfile::tempdir().expect("test directory is writable; qed");
		let (db, nomt) = open(dir.path());
		let config = DatabaseSettings {
			trie_cache_maximum_size: None,
			state_pruning: Some(PruningMode::blocks_pruning(8)),
			source: DatabaseSource::Nomt {
				nomt_path: dir.path().join("nomt"),
				paritydb_path: dir.path().join("meta"),
			},
			blocks_pruning: BlocksPruning::KeepAll,
			pruning_filters: Vec::new(),
			metrics_registry: None,
		};
		let backend =
			Backend::<Block>::from_database(OpenDb::NOMT(db, Arc::new(nomt)), 8, &config, true)?;
		assert!(backend.requires_full_sync());
		assert!(backend.partial_state().is_none());
		assert!(backend.storage.state_db.is_empty());
		let mut op = backend.begin_operation()?;
		op.mark_state_synced()?;
		assert!(matches!(
			backend.commit_operation(op),
			Err(sp_blockchain::Error::Backend(msg)) if msg.contains("full block replay")
		));
		assert!(backend.storage.state_db.is_empty());

		let genesis = insert_header(&backend, 0, Default::default(), None, Default::default());
		assert!(!backend.storage.state_db.is_empty());
		assert!(backend.have_state_at(genesis, 0));
		let next = insert_header(&backend, 1, genesis, None, Default::default());
		assert!(backend.have_state_at(next, 1));

		// A speculative write may never enter the committed delta. Its parent path
		// must still be present when a PVF replays the same execution.
		use sp_state_machine::{
			backend::{AsStateBackend, Backend as _},
			state_backend::{BackendType, ProofRecorder},
			StorageProof,
		};
		let state = backend.state_at(next, sc_client_api::TrieCacheContext::Untrusted)?;
		let recorder = ProofRecorder::<sp_runtime::traits::BlakeTwo256>::new(BackendType::Nomt);
		let inner = state.as_state_backend().expect("e-NOMT state was requested; qed");
		inner.inject_nomt_recorder(recorder.as_nomt_recorder());
		state.hint_write(b"speculative");
		inner.finalize_nomt_recorder();
		let StorageProof::Nomt(proof) = recorder.drain_storage_proof() else {
			panic!("expected an e-NOMT witness");
		};
		assert_eq!(proof.reads, vec![(b"speculative".to_vec(), None)]);
		Ok(())
	}

	#[test]
	fn recover_each_cross_store_commit_boundary() {
		for phase in 0..3 {
			let dir = tempfile::tempdir().unwrap();
			let expected;
			{
				let (db, nomt) = open(dir.path());
				let overlay = update(&nomt, b"state");
				expected = overlay.root().into_inner();
				let mut transaction = Transaction::new();
				transaction.set(columns::META, b"block", b"published");
				transaction.store(columns::TRANSACTION, [7; 32].into(), b"extrinsic".to_vec());
				transaction.reference(columns::TRANSACTION, [7; 32].into());
				prepare(&*db, &nomt, &overlay, &mut transaction).unwrap();
				if phase >= 1 {
					overlay.commit(&nomt).unwrap();
				}
				if phase >= 2 {
					db.commit(transaction).unwrap();
				}
			}
			let (db, nomt) = open(dir.path());
			recover(&*db, &nomt).unwrap();
			assert_eq!(nomt.root().into_inner(), expected);
			assert_eq!(db.get(columns::META, b"block"), Some(b"published".to_vec()));
			assert!(!pending(&*db));
			// Recovery is idempotent, including metadata reference-counted operations.
			recover(&*db, &nomt).unwrap();
			let mut release = Transaction::new();
			release.release(columns::TRANSACTION, [7; 32].into());
			db.commit(release).unwrap();
			assert_eq!(db.get(columns::TRANSACTION, &[7; 32]), Some(b"extrinsic".to_vec()));
			let mut release = Transaction::new();
			release.release(columns::TRANSACTION, [7; 32].into());
			db.commit(release).unwrap();
			assert!(db.get(columns::TRANSACTION, &[7; 32]).is_none());
		}
	}

	#[test]
	fn recovery_rejects_unknown_state_without_publishing_metadata() {
		let dir = tempfile::tempdir().unwrap();
		let (db, nomt) = open(dir.path());
		let overlay = update(&nomt, b"expected");
		let mut transaction = Transaction::new();
		transaction.set(columns::META, b"block", b"published");
		prepare(&*db, &nomt, &overlay, &mut transaction).unwrap();
		drop(overlay);
		update(&nomt, b"unexpected").commit(&nomt).unwrap();
		assert!(recover(&*db, &nomt).is_err());
		assert!(db.get(columns::META, b"block").is_none());
		assert!(pending(&*db));
	}

	#[test]
	fn abrupt_exit_worker() {
		let Some(path) = std::env::var_os("SC_NOMT_CRASH_TEST_DIR") else { return };
		let phase: u8 = std::env::var("SC_NOMT_CRASH_TEST_PHASE").unwrap().parse().unwrap();
		let (db, nomt) = open(std::path::Path::new(&path));
		let overlay = update(&nomt, b"state");
		let mut transaction = Transaction::new();
		transaction.set(columns::META, b"block", b"published");
		prepare(&*db, &nomt, &overlay, &mut transaction).unwrap();
		if phase >= 1 {
			overlay.commit(&nomt).unwrap();
		}
		if phase >= 2 {
			db.commit(transaction).unwrap();
		}
		// Bypass every Rust destructor: no graceful NOMT or ParityDB shutdown.
		std::process::exit(73);
	}

	#[test]
	fn recovery_after_process_exit_without_database_destructors() {
		for phase in 0..3 {
			let dir = tempfile::tempdir().unwrap();
			let status = std::process::Command::new(std::env::current_exe().unwrap())
				.args(["--exact", "nomt_recovery::tests::abrupt_exit_worker", "--nocapture"])
				.env("SC_NOMT_CRASH_TEST_DIR", dir.path())
				.env("SC_NOMT_CRASH_TEST_PHASE", phase.to_string())
				.status()
				.unwrap();
			assert_eq!(status.code(), Some(73));
			let (db, nomt) = open(dir.path());
			recover(&*db, &nomt).unwrap();
			assert_eq!(nomt.read(b"state".to_vec()).unwrap(), Some(b"value".to_vec()));
			assert_eq!(db.get(columns::META, b"block"), Some(b"published".to_vec()));
			assert!(!pending(&*db));
		}
	}
}
