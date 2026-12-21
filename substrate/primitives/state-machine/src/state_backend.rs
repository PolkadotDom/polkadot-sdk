use crate::{
	backend::{AsTrieBackend, Backend, NomtBackendTransaction, StorageIterator},
	stats::StateMachineStats,
	trie_backend::{DefaultCache, TrieBackend, TrieBackendBuilder},
	trie_backend_essence::TrieBackendStorage,
	BackendTransaction, DeltaKeyOp, EstimationTrie, IterArgs, NomtStorageProof, StorageKey,
	StorageProof, StorageValue, TrieCacheProvider, UsageInfo,
};

use alloc::vec::Vec;
use codec::{Codec, Encode};
use core::ops::DerefMut;
use hash_db::Hasher;
use nomt::{
	hasher::Blake3Hasher, KeyReadWrite, Nomt, NomtIterator, Overlay as NomtOverlay, Session,
	SessionParams, WitnessMode,
};
use nomt_core::witness::{Witness as NomtWitness, WitnessSizeEstimator};
use parking_lot::{ArcRwLockReadGuard, Mutex, RwLock};
use sp_core::storage::{ChildInfo, StateVersion};
use sp_trie::recorder::Recorder;
use std::{
	cell::RefCell,
	collections::{BTreeMap, HashMap},
	sync::Arc,
};
use trie_db::RecordedForKey;

/// Select the state scheme and the parent state to read during execution.
pub enum StateBackendBuilder<S: TrieBackendStorage<H>, H: Hasher, C = DefaultCache<H>> {
	/// Open a Substrate trie at a known root.
	Trie {
		/// Source of trie nodes.
		storage: S,
		/// Root of the parent state.
		root: H::Out,
		/// Optional recorder of visited trie nodes.
		recorder: Option<Recorder<H>>,
		/// Optional trie cache shared across reads.
		cache: Option<C>,
	},
	/// Open an e-NOMT session on the committed database and any pending ancestors.
	Nomt {
		/// Read guard that keeps the committed base stable for the session.
		db: ArcRwLockReadGuard<parking_lot::RawRwLock, Nomt<Blake3Hasher>>,
		/// Pending ancestor overlays, newest first.
		overlay: Option<Vec<Arc<NomtOverlay>>>,
	},
}

impl<S, H> StateBackendBuilder<S, H>
where
	S: TrieBackendStorage<H>,
	H: Hasher,
	H::Out: Codec,
{
	/// Build a trie view without a cache or recorder.
	pub fn new_trie(storage: S, root: H::Out) -> Self {
		Self::Trie { storage, root, recorder: None, cache: None }
	}

	/// Build an e-NOMT view of the committed state.
	pub fn new_nomt(db: ArcRwLockReadGuard<parking_lot::RawRwLock, Nomt<Blake3Hasher>>) -> Self {
		Self::Nomt { db, overlay: None }
	}
}

impl<S, H, C> StateBackendBuilder<S, H, C>
where
	S: TrieBackendStorage<H>,
	H: Hasher,
	H::Out: Codec,
	C: TrieCacheProvider<H> + Send + Sync,
{
	/// Open a second view of the same parent with a fresh [`ProofRecorder`].
	pub fn new_with_recorder(backend: &StateBackend<S, H, C>) -> StateBackend<&S, H, &C> {
		match &backend.inner {
			InnerStateBackend::Trie(trie_backend) => {
				let recorder_backend = TrieBackendBuilder::wrap(trie_backend)
					.with_recorder(Default::default())
					.build();
				StateBackend { inner: InnerStateBackend::Trie(recorder_backend) }
			},
			InnerStateBackend::Nomt { db, maybe_overlays, .. } => {
				let nomt_rwlock = ArcRwLockReadGuard::rwlock(db);
				let recorder = ProofRecorder::<H>::new(BackendType::Nomt);

				let nomt_backend = StateBackend::<&S, H, &C>::new_nomt_backend(
					// The source backend already holds this lock. A queued writer must
					// not block acquisition of a second read guard from the same reader.
					RwLock::read_arc_recursive(nomt_rwlock),
					maybe_overlays.clone(),
				);
				nomt_backend.inject_nomt_recorder(recorder.as_nomt_recorder());
				nomt_backend
			},
		}
	}

	/// Build a trie view with the supplied cache.
	pub fn new_trie_with_cache(storage: S, root: H::Out, cache: C) -> Self {
		Self::Trie { storage, root, recorder: None, cache: Some(cache) }
	}

	/// Set or remove the trie recorder. Leaves an e-NOMT builder unchanged.
	pub fn with_trie_optional_recorder(mut self, new_recorder: Option<Recorder<H>>) -> Self {
		if let StateBackendBuilder::Trie { recorder, .. } = &mut self {
			*recorder = new_recorder;
		}
		self
	}

	/// Attach e-NOMT ancestor overlays, newest first. Leaves a trie builder unchanged.
	pub fn with_nomt_overlay(mut self, nomt_overlay: Vec<Arc<NomtOverlay>>) -> Self {
		if let StateBackendBuilder::Nomt { overlay, .. } = &mut self {
			*overlay = Some(nomt_overlay);
		}
		self
	}

	/// Set or remove the trie cache. Panics on an e-NOMT builder.
	pub fn with_trie_optional_cache<LC>(self, cache: Option<LC>) -> StateBackendBuilder<S, H, LC> {
		match self {
			StateBackendBuilder::Trie { storage, root, recorder, .. } => {
				StateBackendBuilder::Trie { storage, root, recorder, cache }
			},
			_ => unreachable!(),
		}
	}

	/// Attach a trie cache. Panics on an e-NOMT builder.
	pub fn with_trie_cache<LC>(self, cache: LC) -> StateBackendBuilder<S, H, LC> {
		match self {
			StateBackendBuilder::Trie { storage, root, recorder, .. } => {
				StateBackendBuilder::Trie { storage, root, recorder, cache: Some(cache) }
			},
			_ => unreachable!(),
		}
	}

	/// Open the configured state view. The e-NOMT overlays must form a valid ancestor chain.
	pub fn build(self) -> StateBackend<S, H, C> {
		match self {
			StateBackendBuilder::Trie { storage, root, recorder, cache } => {
				let trie_backend = TrieBackendBuilder::<S, H>::new(storage, root)
					.with_optional_cache(cache)
					.with_optional_recorder(recorder)
					.build();
				StateBackend::new_trie_backend(trie_backend)
			},
			StateBackendBuilder::Nomt { db, overlay } => {
				StateBackend::new_nomt_backend(db, overlay)
			},
		}
	}
}

enum InnerStateBackend<S: TrieBackendStorage<H>, H: Hasher, C> {
	Trie(TrieBackend<S, H, C>),
	Nomt {
		read_recorder: RefCell<Option<NomtReadRecorder>>,
		session: RefCell<Option<Arc<Session<Blake3Hasher>>>>,
		root: H::Out,
		maybe_overlays: Option<Vec<Arc<NomtOverlay>>>,
		// NOTE: This needs to be placed after the session so the drop order
		// unlock properly the read-locks.
		db: ArcRwLockReadGuard<parking_lot::RawRwLock, Nomt<Blake3Hasher>>,
	},
}

/// A read view of an immutable parent state backed by a Substrate trie or e-NOMT.
///
/// e-NOMT supports native iteration, point proofs and proofs of an empty prefix.
/// Child storage and authenticated iteration over nonempty ranges are unsupported.
/// Callers must use trie-specific methods only when the selected backend is a trie.
pub struct StateBackend<S: TrieBackendStorage<H>, H: Hasher, C = DefaultCache<H>> {
	inner: InnerStateBackend<S, H, C>,
}

impl<S: TrieBackendStorage<H>, H: Hasher, C> core::fmt::Debug for StateBackend<S, H, C> {
	fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
		match &self.inner {
			InnerStateBackend::Trie(_) => write!(f, "TrieBackend"),
			InnerStateBackend::Nomt { .. } => write!(f, "NomtBackend"),
		}
	}
}

impl<S, H, C> StateBackend<S, H, C>
where
	S: TrieBackendStorage<H>,
	H: Hasher,
	H::Out: Codec,
	C: TrieCacheProvider<H> + Send + Sync,
{
	fn new_trie_backend(trie_backend: TrieBackend<S, H, C>) -> Self {
		Self { inner: InnerStateBackend::Trie(trie_backend) }
	}

	fn new_nomt_backend(
		db: ArcRwLockReadGuard<parking_lot::RawRwLock, Nomt<Blake3Hasher>>,
		maybe_overlays: Option<Vec<Arc<NomtOverlay>>>,
	) -> Self {
		// NOTE: initially every nomt session has no witness mode attached,
		// once the recorder is injected the session is dropped and a fresh
		// one with enabled witnesses is created.

		let overlays = maybe_overlays.clone().unwrap_or(vec![]);
		let root = overlays.first().map_or_else(|| db.root(), |overlay| overlay.root());
		let params = SessionParams::default()
			.witness_mode(WitnessMode::disabled())
			.overlay(overlays.iter().map(|o| o.as_ref()))
			.unwrap();
		let session = RefCell::new(Some(Arc::new(db.begin_session(params))));

		Self {
			inner: InnerStateBackend::Nomt {
				read_recorder: RefCell::new(None),
				session,
				root: sp_core::hash::convert_hash(&root.into_inner()),
				maybe_overlays,
				db,
			},
		}
	}

	/// Start a witness-producing session using the shared e-NOMT read set.
	///
	/// Panics on a trie backend or if this view already has a recorder.
	pub fn inject_nomt_recorder(&self, new_recorder: NomtReadRecorder) {
		match &self.inner {
			InnerStateBackend::Nomt { session, read_recorder, maybe_overlays, db, .. } => {
				// PANIC: A recorder cannot be inserted twice.
				assert!(read_recorder.borrow().is_none());

				// Create a new nomt session.
				let overlays = maybe_overlays.clone().unwrap_or(vec![]);
				let params = SessionParams::default()
					.witness_mode(new_recorder.witness_mode())
					.overlay(overlays.iter().map(|o| o.as_ref()))
					.unwrap();
				let new_session = Arc::new(db.begin_session(params));
				*session.borrow_mut() = Some(new_session);

				*read_recorder.borrow_mut() = Some(new_recorder);
			},
			_ => unreachable!(),
		}
	}

	/// Finish a point witness against immutable parent state, including reads made
	/// after an earlier root calculation. Finalized writes are recorded as parent reads.
	pub fn finalize_nomt_recorder(&self) {
		if let InnerStateBackend::Nomt { read_recorder, session, maybe_overlays, db, .. } =
			&self.inner
		{
			let Some(recorder) = read_recorder.borrow().clone() else { return };
			recorder.join_staging_reads();
			let mut shared = recorder.shared.lock();
			let accesses = shared
				.reads
				.iter()
				.map(|(key, value)| (key.clone(), KeyReadWrite::Read(value.clone())))
				.collect();
			let current = Arc::into_inner(session.borrow_mut().take().expect("Open NOMT session"))
				.expect("NOMT session is owned exclusively by this backend");
			shared.witness = current
				.finish(accesses)
				.expect("Unable to finish authenticated NOMT read session")
				.take_witness();
			shared.last_witness_estimate = shared.witness.as_ref().map_or(0, Encode::encoded_size);
			let overlays = maybe_overlays.clone().unwrap_or_default();
			let params = SessionParams::default()
				.witness_mode(recorder.witness_mode())
				.overlay(overlays.iter().map(|overlay| overlay.as_ref()))
				.unwrap();
			let next = Arc::new(db.begin_session(params));
			*session.borrow_mut() = Some(next);
		}
	}

	/// Consume this view, finalizing any e-NOMT witness before returning the recorder.
	pub fn get_recorder(self) -> Option<ProofRecorder<H>> {
		self.finalize_nomt_recorder();
		match self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.extract_recorder().map(ProofRecorder::Trie)
			},
			InnerStateBackend::Nomt { read_recorder, .. } => {
				read_recorder.into_inner().map(ProofRecorder::Nomt)
			},
		}
	}

	fn trie(&self) -> Option<&TrieBackend<S, H, C>> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => Some(trie_backend),
			InnerStateBackend::Nomt { .. } => None,
		}
	}
}

impl<S, H, C> StateBackend<S, H, C>
where
	S: TrieBackendStorage<H>,
	H: Hasher,
	H::Out: Codec,
	C: TrieCacheProvider<H> + Send + Sync,
{
	/// Parent root, including any e-NOMT ancestor overlays attached to this view.
	pub fn root(&self) -> &H::Out {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.root(),
			InnerStateBackend::Nomt { root, .. } => root,
		}
	}
}

const NOMT_CHILD_UNSUPPORTED: &str =
	"This NOMT state scheme does not support child storage; use a runtime without child storage";
const NOMT_KEY_TOO_LONG: &str = "NOMT state keys must not exceed 1024 bytes";
const NOMT_STORED_KEY_INVALID: &str = "NOMT stored state keys must contain 1..=1024 bytes";

fn check_nomt_key(key: &[u8]) -> Result<(), crate::DefaultError> {
	if key.len() > nomt_core::trie::MAX_KEY_PATH_LEN {
		Err(NOMT_KEY_TOO_LONG.into())
	} else {
		Ok(())
	}
}

// Empty prefixes and iteration cursors are valid, but NOMT's persistent B-tree
// cannot store an empty key. Keep that distinction explicit at the SDK boundary.
fn check_nomt_stored_key(key: &[u8]) -> Result<(), crate::DefaultError> {
	check_nomt_key(key)?;
	if key.is_empty() {
		Err(NOMT_STORED_KEY_INVALID.into())
	} else {
		Ok(())
	}
}

/// Exclusive lexicographic bound for all keys beginning with `prefix`.
/// Empty and all-0xff prefixes have no finite upper bound.
fn prefix_end(prefix: &[u8]) -> Option<Vec<u8>> {
	let last = prefix.iter().rposition(|byte| *byte != u8::MAX)?;
	let mut end = prefix[..=last].to_vec();
	end[last] += 1;
	Some(end)
}

/// Runtime API calls repeatedly open fresh views and load the same multi-page Wasm.
/// Check the current view's e-NOMT value hash (including pending overlays) on every
/// lookup. Cache at most one verified blob across views, never a block or a key alone.
/// Proof-recording reads must still traverse the full value for witness estimation.
fn runtime_code(session: &Session<Blake3Hasher>) -> Result<Option<StorageValue>, String> {
	use nomt_core::hasher::ValueHasher;
	use sp_core::storage::well_known_keys::CODE;

	static CACHE: Mutex<Option<([u8; 32], Arc<[u8]>)>> = Mutex::new(None);
	let Some(hash) = session.read_hash(CODE.to_vec()).map_err(|e| format!("{e:?}"))? else {
		return Ok(None);
	};
	let hit = CACHE
		.lock()
		.as_ref()
		.filter(|(key, _)| *key == hash)
		.map(|(_, data)| data.clone());
	if let Some(data) = hit {
		return Ok(Some(data.to_vec()));
	}
	let code = session
		.read(CODE.to_vec())
		.map_err(|e| format!("{e:?}"))?
		.ok_or("e-NOMT runtime code missing for stored hash")?;
	if Blake3Hasher::hash_value(&code) != hash {
		return Err("e-NOMT runtime code does not match stored hash".into());
	}
	if code.len() <= 8 * 1024 * 1024 {
		*CACHE.lock() = Some((hash, Arc::from(code.as_slice())));
	}
	Ok(Some(code))
}

impl<S, H, C> Backend<H> for StateBackend<S, H, C>
where
	S: TrieBackendStorage<H>,
	H: Hasher,
	H::Out: Codec + Ord,
	C: TrieCacheProvider<H> + Send + Sync,
{
	type Error = crate::DefaultError;
	type TrieBackendStorage = S;
	type RawIter = RawIter<S, H, C>;

	fn storage(&self, key: &[u8]) -> Result<Option<StorageValue>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.storage(key),
			InnerStateBackend::Nomt { session, read_recorder, .. } => {
				check_nomt_stored_key(key)?;
				if key == sp_core::storage::well_known_keys::CODE &&
					read_recorder.borrow().is_none()
				{
					return runtime_code(session.borrow().as_ref().ok_or("Session must be open")?);
				}
				// TODO: if read recorder is enabled there could be a `warm_up` read to
				// reduce the i/o required during the commit.
				// The same applies for writes, that otherwise are entirely traversed
				// while committing the db.

				let val = session
					.borrow()
					.as_ref()
					.ok_or("Session must be open".to_string())?
					.read(key.to_vec())
					.map_err(|e| format!("{e:?}"))?;

				// TODO: lock acquisition within the critical path is not the best
				// thing to do. This should be refactored with a lock free data structure
				// such as an imbl map.
				if let Some(ref nomt_recorder) = read_recorder.borrow_mut().as_ref() {
					let mut shared = nomt_recorder.shared.lock();
					shared.staging_reads.insert(key.to_vec(), val.clone());
				}
				Ok(val)
			},
		}
	}

	fn hint_write(&self, key: &[u8]) {
		match &self.inner {
			InnerStateBackend::Trie(_) => (),
			InnerStateBackend::Nomt { session, read_recorder, .. } => {
				assert!(check_nomt_stored_key(key).is_ok(), "{NOMT_STORED_KEY_INVALID}");
				if read_recorder.borrow().is_some() {
					// A write needs its parent path even when runtime code never reads it.
					self.storage(key).expect("Unable to record NOMT write path");
				} else {
					session.borrow().as_ref().expect("Session must be open").warm_up(key.to_vec());
				}
			},
		}
	}

	fn storage_hash(&self, key: &[u8]) -> Result<Option<H::Out>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.storage_hash(key),
			// The Externalities value hash is H, regardless of the state commitment's
			// internal hasher. Reading also records the value when proving execution.
			InnerStateBackend::Nomt { .. } => Ok(self.storage(key)?.map(|value| H::hash(&value))),
		}
	}

	fn child_storage(
		&self,
		child_info: &ChildInfo,
		key: &[u8],
	) -> Result<Option<Vec<u8>>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.child_storage(child_info, key),
			InnerStateBackend::Nomt { .. } => Err(NOMT_CHILD_UNSUPPORTED.into()),
		}
	}

	fn child_storage_hash(
		&self,
		child_info: &ChildInfo,
		key: &[u8],
	) -> Result<Option<H::Out>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.child_storage_hash(child_info, key)
			},
			InnerStateBackend::Nomt { .. } => Err(NOMT_CHILD_UNSUPPORTED.into()),
		}
	}

	fn closest_merkle_value(
		&self,
		key: &[u8],
	) -> Result<Option<sp_trie::MerkleValue<H::Out>>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.closest_merkle_value(key),
			InnerStateBackend::Nomt { .. } => {
				Err("NOMT does not expose legacy trie Merkle values".into())
			},
		}
	}

	fn child_closest_merkle_value(
		&self,
		child_info: &ChildInfo,
		key: &[u8],
	) -> Result<Option<sp_trie::MerkleValue<H::Out>>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.child_closest_merkle_value(child_info, key)
			},
			InnerStateBackend::Nomt { .. } => Err(NOMT_CHILD_UNSUPPORTED.into()),
		}
	}

	fn exists_storage(&self, key: &[u8]) -> Result<bool, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.exists_storage(key),
			InnerStateBackend::Nomt { .. } => Ok(self.storage(key)?.is_some()),
		}
	}

	fn exists_child_storage(
		&self,
		child_info: &ChildInfo,
		key: &[u8],
	) -> Result<bool, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.exists_child_storage(child_info, key)
			},
			InnerStateBackend::Nomt { .. } => Err(NOMT_CHILD_UNSUPPORTED.into()),
		}
	}

	fn next_storage_key(&self, key: &[u8]) -> Result<Option<Vec<u8>>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.next_storage_key(key),
			InnerStateBackend::Nomt { .. } => {
				let mut iter = self.raw_iter(IterArgs {
					start_at: Some(key),
					start_at_exclusive: true,
					..Default::default()
				})?;
				iter.next_key(self).transpose()
			},
		}
	}

	fn next_child_storage_key(
		&self,
		child_info: &ChildInfo,
		key: &[u8],
	) -> Result<Option<Vec<u8>>, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.next_child_storage_key(child_info, key)
			},
			InnerStateBackend::Nomt { .. } => Err(NOMT_CHILD_UNSUPPORTED.into()),
		}
	}

	fn storage_root<'a>(
		&self,
		delta: impl Iterator<Item = (&'a [u8], Option<&'a [u8]>)>,
		state_version: StateVersion,
	) -> (H::Out, BackendTransaction<H>) {
		// NOTE: used to benchmark how much time did it take to calculate the storage root
		// and copute the required db changes.
		// let init_time = std::time::Instant::now();
		let res = match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.storage_root(delta, state_version)
			},
			InnerStateBackend::Nomt { session, read_recorder, maybe_overlays, db, .. } => {
				let delta: Vec<_> = delta.collect();
				// Validate the entire write set before consuming the session or producing
				// an overlay. Out-of-scheme keys must never reach the NOMT updater.
				assert!(
					delta.iter().all(|(key, _)| check_nomt_stored_key(key).is_ok()),
					"{NOMT_STORED_KEY_INVALID}"
				);
				if read_recorder.borrow().is_some() {
					for (key, _) in &delta {
						self.storage(key).expect("Unable to record finalized NOMT write path");
					}
				}
				// Merge the reads from this session before performing the update.
				let read_recorder = read_recorder.borrow_mut();

				let reads = read_recorder.as_ref().map(|read_recorder| {
					read_recorder.join_staging_reads();

					let read_recorder = read_recorder.shared.lock();
					// TODO: Reads currently need to be moved within the Proof, which
					// requires cloning them here. It would be better to avoid this cloning.
					read_recorder.reads.clone()
				});

				// TODO: `if let` refactor.
				let mut actual_access: Vec<_> = if reads.is_none() {
					delta
						.into_iter()
						.map(|(key, maybe_val)| {
							let key = key.to_vec();
							// NOTE: use in case of rollbacks enabled.
							// session.borrow().as_ref().unwrap().preserve_prior_value(key.clone());
							(
								key,
								KeyReadWrite::Write(
									maybe_val.as_ref().map(|inner_val| inner_val.to_vec()),
								),
							)
						})
						.collect()
				} else {
					// UNWRAP: Above reads have been checked to not be None.
					// let mut reads = reads.unwrap().lock();
					let mut reads = reads.unwrap();
					let mut actual_access = vec![];
					for (key, maybe_val) in delta.into_iter() {
						let maybe_val = maybe_val.as_ref().map(|inner_val| inner_val.to_vec());
						let key = key.to_vec();
						// NOTE: use in case of rollbacks enabled.
						// session.borrow().as_ref().unwrap().preserve_prior_value(key.clone());
						let key_read_write = match reads.remove(&key) {
							Some(prev_val) => KeyReadWrite::ReadThenWrite(prev_val, maybe_val),
							None => KeyReadWrite::Write(maybe_val),
						};
						actual_access.push((key, key_read_write));
					}
					actual_access
						.extend(reads.into_iter().map(|(key, val)| (key, KeyReadWrite::Read(val))));
					actual_access
				};

				actual_access.sort_by(|(k1, _), (k2, _)| k1.cmp(k2));

				// NOTE: Used for debugging
				// {
				// 	use std::io::Write;
				// 	let serialization = serde_json::to_string(&actual_access).unwrap();
				// 	let mut n = 0;
				// 	let mut path_name = format!("actual{}", n);
				// 	while std::fs::exists(&path_name).unwrap() {
				// 		n += 1;
				// 		path_name = format!("actual{}", n);
				// 	}
				// 	let mut output = std::fs::File::create(path_name).unwrap();
				//     write!(output, "{}", serialization);
				// }

				// UNWRAP: Session is expected to be valid and the only Arc remained.
				let current_session = std::mem::take(session.borrow_mut().deref_mut()).unwrap();
				let current_session = Arc::into_inner(current_session).unwrap();

				// NOTE: this unwrap will for sure need to be properly handled.
				// UNWRAP: no panic are expected by finishing the nomt session.
				let mut finished = current_session.finish(actual_access).unwrap();
				let witness = finished.take_witness();

				if let Some(witness) = witness {
					if let Some(read_recorder) = read_recorder.as_ref() {
						let mut shared = read_recorder.shared.lock();
						shared.last_witness_estimate = witness.encoded_size();
						shared.witness.replace(witness);
					}
				}

				let root = finished.root().into_inner();
				let overlay = finished.into_overlay();

				// A backend represents immutable parent state. Root queries do not apply
				// their delta to it, and callers may keep reading or calculate another root.
				let overlays = maybe_overlays.clone().unwrap_or_default();
				let witness_mode = if let Some(recorder) = read_recorder.as_ref() {
					recorder.witness_mode()
				} else {
					WitnessMode::disabled()
				};
				let params = SessionParams::default()
					.witness_mode(witness_mode)
					.overlay(overlays.iter().map(|overlay| overlay.as_ref()))
					.unwrap();
				let next_session = Arc::new(db.begin_session(params));
				*session.borrow_mut() = Some(next_session);

				(
					sp_core::hash::convert_hash(&root),
					BackendTransaction::new_nomt_transaction(NomtBackendTransaction {
						transaction: overlay,
					}),
				)
			},
		};

		res
	}

	fn child_storage_root<'a>(
		&self,
		child_info: &ChildInfo,
		delta: impl Iterator<Item = (&'a [u8], Option<&'a [u8]>)>,
		state_version: StateVersion,
	) -> Option<(H::Out, bool, BackendTransaction<H>)> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.child_storage_root(child_info, delta, state_version)
			},
			// This trait cannot return an error. Fail the runtime operation rather than
			// silently aliasing child keys into the top-level namespace.
			InnerStateBackend::Nomt { .. } => panic!("{NOMT_CHILD_UNSUPPORTED}"),
		}
	}

	fn record_proof_for_dirty_keys<'a>(
		&self,
		delta: impl Iterator<Item = (&'a [u8], DeltaKeyOp)>,
		estimation_trie: &mut Option<EstimationTrie<H>>,
		state_version: StateVersion,
	) {
		match &self.inner {
			InnerStateBackend::Trie(trie) => {
				trie.record_proof_for_dirty_keys(delta, estimation_trie, state_version)
			},
			InnerStateBackend::Nomt { read_recorder, .. } => {
				// NOMT proves both updates and deletions against the immutable parent.
				// No mutable estimation trie is needed. Repeated paths are deduplicated
				// in the read recorder, including those captured by hint_write.
				if read_recorder.borrow().is_some() {
					for (key, _) in delta {
						self.hint_write(key);
					}
				}
			},
		}
	}

	fn record_proof_for_child_dirty_keys<'a>(
		&self,
		child_info: &ChildInfo,
		delta: impl Iterator<Item = (&'a [u8], DeltaKeyOp)>,
		estimation_trie: &mut Option<EstimationTrie<H>>,
		state_version: StateVersion,
	) {
		match &self.inner {
			InnerStateBackend::Trie(trie) => trie.record_proof_for_child_dirty_keys(
				child_info,
				delta,
				estimation_trie,
				state_version,
			),
			InnerStateBackend::Nomt { .. } => panic!("{NOMT_CHILD_UNSUPPORTED}"),
		}
	}

	fn raw_iter(&self, args: IterArgs) -> Result<Self::RawIter, Self::Error> {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => {
				trie_backend.raw_iter(args).map(|iter| Self::RawIter::new_trie_iterator(iter))
			},
			InnerStateBackend::Nomt { session, read_recorder, .. } => {
				if read_recorder.borrow().is_some() {
					assert!(args.child_info.is_none(), "{NOMT_CHILD_UNSUPPORTED}");
					assert!(
						args.prefix.is_none_or(|prefix| check_nomt_key(prefix).is_ok()) &&
							args.start_at.is_none_or(|start| check_nomt_key(start).is_ok()),
						"Invalid NOMT authenticated range bounds"
					);
				}
				if let Some(prefix) = args.prefix {
					check_nomt_key(prefix)?;
				}
				if let Some(start) = args.start_at {
					check_nomt_key(start)?;
				}
				if args.child_info.is_some() {
					return Err(NOMT_CHILD_UNSUPPORTED.into());
				}
				if read_recorder.borrow().is_some() {
					// The pilot runtime clears an empty EventTopics map on each block.
					// Record its prefix path, allowing the PVF to prove the ENTIRE prefix
					// empty. A sparse bag of point reads cannot prove a nonempty range.
					let prefix = args
						.prefix
						.filter(|prefix| !prefix.is_empty())
						.expect("NOMT authenticated iteration requires a nonempty prefix");
					assert!(
						session
							.borrow()
							.as_ref()
							.expect("Open NOMT session")
							.iterator(prefix.to_vec(), prefix_end(prefix))
							.next()
							.is_none(),
						"NOMT authenticated nonempty ranges are unsupported"
					);
					self.storage(prefix).expect("Unable to record NOMT empty-prefix witness");
					return Ok(Self::RawIter::default());
				}
				Ok(Self::RawIter::new_nomt_iterator(
					session.borrow().as_ref().ok_or("Session must be open")?,
					args,
					read_recorder.borrow().clone(),
				))
			},
		}
	}

	fn register_overlay_stats(&self, stats: &StateMachineStats) {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.register_overlay_stats(stats),
			// NOMT counters are not currently translated into legacy trie metrics.
			InnerStateBackend::Nomt { .. } => (),
		}
	}

	fn usage_info(&self) -> UsageInfo {
		match &self.inner {
			InnerStateBackend::Trie(trie_backend) => trie_backend.usage_info(),
			InnerStateBackend::Nomt { .. } => UsageInfo::empty(),
		}
	}
}

impl<S: TrieBackendStorage<H>, H: Hasher, C> AsTrieBackend<H, C> for StateBackend<S, H, C>
where
	C: TrieCacheProvider<H> + Send + Sync,
	H::Out: Codec,
{
	type TrieBackendStorage = S;

	fn as_trie_backend(&self) -> &TrieBackend<S, H, C> {
		// NOTE: panic for now
		self.trie().unwrap()
	}
}

impl<S: TrieBackendStorage<H>, H: Hasher> crate::backend::AsStateBackend<H> for StateBackend<S, H> {
	type TrieBackendStorage = S;

	fn as_state_backend(&self) -> Option<&StateBackend<S, H>> {
		Some(self)
	}
}

enum InnerRawIter<S, H, C>
where
	H: Hasher,
	H::Out: Codec,
{
	Empty,
	Trie(crate::trie_backend_essence::RawIter<S, H, C, Recorder<H>>),
	Nomt {
		iter: RefCell<std::iter::Peekable<NomtIterator>>,
		maybe_recorder: Option<NomtReadRecorder>,
	},
}

/// Low-level iterator over a state view, including the empty result of a proven empty prefix.
pub struct RawIter<S, H, C>
where
	H: Hasher,
	H::Out: Codec,
{
	inner: InnerRawIter<S, H, C>,
}

impl<S, H, C> RawIter<S, H, C>
where
	H: Hasher,
	H::Out: Codec,
{
	/// Wrap a Substrate trie iterator.
	pub fn new_trie_iterator(
		iter: crate::trie_backend_essence::RawIter<S, H, C, Recorder<H>>,
	) -> Self {
		Self { inner: InnerRawIter::Trie(iter) }
	}

	/// Iterate over a native e-NOMT session using the requested prefix and cursor bounds.
	///
	/// Child storage is unsupported. Recording the returned point values does not prove
	/// that the range is complete.
	pub fn new_nomt_iterator(
		nomt_session: &Session<Blake3Hasher>,
		args: IterArgs,
		maybe_recorder: Option<NomtReadRecorder>,
	) -> Self {
		assert!(args.child_info.is_none(), "{NOMT_CHILD_UNSUPPORTED}");
		let prefix = args.prefix.unwrap_or_default();
		let start = core::cmp::max(prefix, args.start_at.unwrap_or_default()).to_vec();
		let end = prefix_end(prefix);
		if end.as_ref().is_some_and(|end| start >= *end) {
			return Self::default();
		}

		let nomt_iter = RefCell::new(nomt_session.iterator(start.clone(), end).peekable());

		{
			let mut nomt_iter_mut = nomt_iter.borrow_mut();
			match nomt_iter_mut.peek().map(|(key, _val)| key) {
				Some(first_key)
					if args.start_at_exclusive && args.start_at == Some(first_key.as_slice()) =>
				{
					let _ = nomt_iter_mut.next();
				},
				_ => (),
			}
		}

		Self { inner: InnerRawIter::Nomt { iter: nomt_iter, maybe_recorder } }
	}
}

impl<S, H, C> Default for RawIter<S, H, C>
where
	H: Hasher,
	H::Out: Codec,
{
	fn default() -> Self {
		Self { inner: InnerRawIter::Empty }
	}
}

impl<S, H, C> StorageIterator<H> for RawIter<S, H, C>
where
	H: Hasher,
	H::Out: Codec + Ord,
	S: TrieBackendStorage<H>,
	C: TrieCacheProvider<H> + Send + Sync,
{
	type Backend = StateBackend<S, H, C>;
	type Error = crate::DefaultError;

	fn next_key(
		&mut self,
		backend: &Self::Backend,
	) -> Option<core::result::Result<StorageKey, crate::DefaultError>> {
		match &mut self.inner {
			InnerRawIter::Empty => None,
			InnerRawIter::Trie(trie_iter) => trie_iter.next_key(backend.trie().unwrap()),
			InnerRawIter::Nomt { iter, .. } => iter.borrow_mut().next().map(|(key, _val)| Ok(key)),
		}
	}

	fn next_pair(
		&mut self,
		backend: &Self::Backend,
	) -> Option<core::result::Result<(StorageKey, StorageValue), crate::DefaultError>> {
		match &mut self.inner {
			InnerRawIter::Empty => None,
			InnerRawIter::Trie(trie_iter) => trie_iter.next_pair(backend.trie().unwrap()),
			InnerRawIter::Nomt { iter, maybe_recorder } => match iter.borrow_mut().next() {
				Some((key, val)) => {
					if let Some(nomt_recorder) = maybe_recorder {
						nomt_recorder
							.shared
							.lock()
							.staging_reads
							.insert(key.clone(), Some(val.clone()));
					}
					Some(Ok((key, val)))
				},
				None => None,
			},
		}
	}

	fn was_complete(&self) -> bool {
		match &self.inner {
			InnerRawIter::Empty => true,
			InnerRawIter::Trie(trie_iter) => trie_iter.was_complete(),
			InnerRawIter::Nomt { iter, .. } => iter.borrow_mut().peek().is_none(),
		}
	}
}

/// Collect proof material across the runtime calls that build a single block.
/// Clones share the same recording.
#[derive(Clone)]
pub enum ProofRecorder<H: Hasher> {
	/// Collect nodes visited while traversing a Substrate trie.
	Trie(sp_trie::recorder::Recorder<H>),
	/// Collect parent reads and write paths for a final e-NOMT witness.
	Nomt(NomtReadRecorder),
}

impl<H: Hasher> Default for ProofRecorder<H> {
	fn default() -> Self {
		Self::new(BackendType::Trie)
	}
}

/// Shared handle to the e-NOMT parent reads accumulated across execution sessions.
#[derive(Clone)]
pub struct NomtReadRecorder {
	shared: Arc<Mutex<SharedNomtReadRecorder>>,
	// A block records one immutable parent state across many short-lived runtime API
	// sessions. Reuse its packing estimator so each new session need not reread all
	// previously observed keys. The final witness still uses the complete read set.
	estimator: Arc<RwLock<WitnessSizeEstimator>>,
}

/// Read sets, witness size estimate and finalized witness shared by recorder handles.
pub struct SharedNomtReadRecorder {
	last_witness_estimate: usize,
	reads: BTreeMap<Vec<u8>, Option<Vec<u8>>>,
	staging_reads: BTreeMap<Vec<u8>, Option<Vec<u8>>>,
	witness: Option<NomtWitness>,
}

impl NomtReadRecorder {
	fn witness_mode(&self) -> WitnessMode {
		WitnessMode::EnabledWithEstimation(self.estimator.clone())
	}

	fn join_staging_reads(&self) {
		let mut shared = self.shared.lock();
		let staging_reads: BTreeMap<Vec<u8>, Option<Vec<u8>>> =
			std::mem::take(&mut shared.staging_reads);
		shared.reads.extend(staging_reads.into_iter());
	}

	fn drain_storage_proof(self) -> NomtStorageProof {
		self.join_staging_reads();
		let mut shared = self.shared.lock();
		// UNWRAP: the recorder is moved here, it is not expected to be used anymore
		// within other state backends.
		let witness = shared.witness.take().unwrap();
		let reads: Vec<_> =
			core::mem::take::<BTreeMap<Vec<u8>, Option<Vec<u8>>>>(&mut shared.reads)
				.into_iter()
				.collect();
		NomtStorageProof { witness, reads }
	}
}

/// Selects the state scheme used to record execution proofs.
#[derive(PartialEq, Eq)]
pub enum BackendType {
	/// Substrate state trie.
	Trie,
	/// e-NOMT database and witness format.
	Nomt,
}

impl<H: Hasher> ProofRecorder<H> {
	/// Create an empty recorder for the selected state scheme.
	pub fn new(backend_type: BackendType) -> Self {
		match backend_type {
			BackendType::Trie => ProofRecorder::Trie(Default::default()),
			BackendType::Nomt => ProofRecorder::Nomt(NomtReadRecorder {
				estimator: Arc::new(RwLock::new(WitnessSizeEstimator::new())),
				shared: Arc::new(Mutex::new(SharedNomtReadRecorder {
					last_witness_estimate: 0,
					reads: Default::default(),
					staging_reads: Default::default(),
					witness: None,
				})),
			}),
		}
	}

	/// Create a trie recorder that skips nodes already included in a block bundle.
	/// e-NOMT requires a complete witness for each parent state.
	pub fn with_ignored_nodes(ignored_nodes: sp_trie::recorder::IgnoredNodes<H::Out>) -> Self {
		Self::Trie(sp_trie::recorder::Recorder::with_ignored_nodes(ignored_nodes))
	}

	/// Clone the trie recorder handle. Panics for e-NOMT.
	pub fn as_trie_recorder(&self) -> sp_trie::recorder::Recorder<H> {
		match self {
			ProofRecorder::Trie(trie_recorder) => trie_recorder.clone(),
			_ => unreachable!(),
		}
	}

	/// Clone the e-NOMT recorder handle. Panics for a Substrate trie.
	pub fn as_nomt_recorder(&self) -> NomtReadRecorder {
		match self {
			ProofRecorder::Nomt(nomt_read_recorder) => nomt_read_recorder.clone(),
			_ => unreachable!(),
		}
	}

	/// Take the proof from the shared recording.
	///
	/// For e-NOMT, first finalize the witness via [`StateBackend::finalize_nomt_recorder`]
	/// or [`StateBackend::get_recorder`]. Draining without a witness panics.
	pub fn drain_storage_proof(self) -> StorageProof {
		match self {
			ProofRecorder::Trie(trie_recorder) => {
				StorageProof::Trie(trie_recorder.drain_storage_proof())
			},
			ProofRecorder::Nomt(nomt_recorder) => {
				StorageProof::Nomt(nomt_recorder.drain_storage_proof())
			},
		}
	}

	/// Snapshot a live trie recording without draining it.
	///
	/// Panics for e-NOMT, which requires session finalization before proof extraction.
	pub fn to_storage_proof(&self) -> StorageProof {
		match self {
			Self::Trie(recorder) => StorageProof::Trie(recorder.to_storage_proof()),
			Self::Nomt(_) => panic!("NOMT proof snapshots require session finalization via get_recorder; live snapshots are unsupported"),
		}
	}

	/// Estimate bytes for block packing, including recorded values for e-NOMT.
	///
	/// The runtime uses [`sp_trie::ProofSizeProvider`] separately. For e-NOMT it
	/// reports a fixed upper bound so execution is independent of session timing.
	pub fn estimate_encoded_size(&self) -> usize {
		self.inner_estimate_encoded_size()
	}

	fn inner_estimate_encoded_size(&self) -> usize {
		match &self {
			ProofRecorder::Trie(recorder) => recorder.estimate_encoded_size(),
			ProofRecorder::Nomt(nomt_read_recorder) => {
				let recorder = nomt_read_recorder.shared.lock();
				let nomt_witness_estimation =
					nomt_read_recorder.estimator.read().estimate().byte_length;
				// Counting staged duplicates twice is conservative during transactions.
				let read_bytes = recorder
					.reads
					.iter()
					.chain(recorder.staging_reads.iter())
					.fold(0usize, |total, (key, value)| {
						total.saturating_add((key, value).encoded_size())
					});
				nomt_witness_estimation
					.max(recorder.last_witness_estimate)
					.saturating_add(read_bytes)
					.saturating_add(16)
			},
		}
	}

	/// Discard the recorded trie nodes. Panics for e-NOMT, which needs a fresh recorder.
	pub fn reset(&self) {
		match self {
			Self::Trie(recorder) => recorder.reset(),
			Self::Nomt(_) => panic!(
				"Resetting a live NOMT proof session is unsupported; create a fresh recorder"
			),
		}
	}

	/// Return per-key trie metadata. Panics for e-NOMT, which has no trie-node metadata.
	pub fn recorded_keys(&self) -> HashMap<H::Out, HashMap<Arc<[u8]>, RecordedForKey>> {
		match self {
			Self::Trie(recorder) => recorder.recorded_keys(),
			Self::Nomt(_) => panic!("NOMT does not expose legacy trie-node recording metadata"),
		}
	}

	/// Start a trie recording transaction. e-NOMT retains reads across nested transactions.
	pub fn start_transaction(&self) {
		match self {
			ProofRecorder::Trie(recorder) => recorder.start_transaction(),
			// Retain every read, including reads in nested or rolled-back transactions:
			// they can affect control flow even when their writes are discarded.
			ProofRecorder::Nomt(_) => (),
		}
	}

	/// Roll back the trie recording transaction. e-NOMT keeps reads because even
	/// discarded writes can depend on earlier execution decisions.
	pub fn rollback_transaction(&self) -> Result<(), ()> {
		match self {
			ProofRecorder::Trie(recorder) => recorder.rollback_transaction(),
			ProofRecorder::Nomt(nomt_read_recorder) => {
				nomt_read_recorder.join_staging_reads();
				Ok(())
			},
		}
	}

	/// Commit the trie recording transaction or merge staged e-NOMT reads.
	pub fn commit_transaction(&self) -> Result<(), ()> {
		match self {
			ProofRecorder::Trie(recorder) => recorder.commit_transaction(),
			ProofRecorder::Nomt(nomt_read_recorder) => {
				nomt_read_recorder.join_staging_reads();
				Ok(())
			},
		}
	}
}

impl<H: Hasher> sp_trie::ProofSizeProvider for ProofRecorder<H> {
	fn estimate_encoded_size(&self) -> usize {
		match &self {
			ProofRecorder::Trie(recorder) => recorder.estimate_encoded_size(),
			// Consensus-visible metering is deterministic and independent of collator
			// claims. The pilot runtime disables proof-weight reclamation. Packing uses
			// the separate inherent method above; final encoded proofs enforce this cap.
			ProofRecorder::Nomt(_) => crate::MAX_NOMT_PROOF_BYTES,
		}
	}
}

#[cfg(test)]
mod tests {
	use super::*;
	use codec::Decode;
	use sp_core::Blake2Hasher;

	type TestBackend = StateBackend<sp_trie::PrefixedMemoryDB<Blake2Hasher>, Blake2Hasher>;

	fn with_backend(entries: &[(&[u8], &[u8])], run: impl FnOnce(TestBackend)) {
		with_backend_concurrency(entries, 1, run)
	}

	fn with_backend_concurrency(
		entries: &[(&[u8], &[u8])],
		commit_concurrency: usize,
		run: impl FnOnce(TestBackend),
	) {
		let path = std::env::temp_dir().join(format!(
			"substrate-nomt-state-{}-{}",
			std::process::id(),
			rand::random::<u64>()
		));
		let mut options = nomt::Options::new();
		options.path(path.clone());
		options.commit_concurrency(commit_concurrency);
		options.hashtable_buckets(64_000);
		let db = Nomt::<Blake3Hasher>::open(options).unwrap();
		let mut access: Vec<_> = entries
			.iter()
			.map(|(key, value)| (key.to_vec(), KeyReadWrite::Write(Some(value.to_vec()))))
			.collect();
		access.sort_by(|a, b| a.0.cmp(&b.0));
		db.begin_session(SessionParams::default())
			.finish(access)
			.unwrap()
			.commit(&db)
			.unwrap();
		let db = Arc::new(RwLock::new(db));
		run(TestBackend::new_nomt_backend(RwLock::read_arc(&db), None));
		drop(db);
		std::fs::remove_dir_all(path).unwrap();
	}

	fn keys(backend: &TestBackend, args: IterArgs) -> Vec<Vec<u8>> {
		let mut iter = backend.raw_iter(args).unwrap();
		let mut result = Vec::new();
		while let Some(key) = iter.next_key(backend) {
			result.push(key.unwrap());
		}
		assert!(iter.was_complete());
		result
	}

	#[test]
	fn nomt_recorder_preserves_estimate_and_reads_across_api_sessions() {
		with_backend(&[(b"a", b"one"), (b"b", b"two")], |parent| {
			let InnerStateBackend::Nomt { db, .. } = &parent.inner else { unreachable!() };
			let recorder = ProofRecorder::<Blake2Hasher>::new(BackendType::Nomt);
			let view = || {
				let backend = TestBackend::new_nomt_backend(
					RwLock::read_arc(ArcRwLockReadGuard::rwlock(db)),
					None,
				);
				backend.inject_nomt_recorder(recorder.as_nomt_recorder());
				backend
			};
			let first = view();
			assert_eq!(first.storage(b"a").unwrap().as_deref(), Some(&b"one"[..]));
			recorder.commit_transaction().unwrap();
			let estimate = recorder.estimate_encoded_size();
			drop(first);
			assert_eq!(recorder.estimate_encoded_size(), estimate);
			let second = view();
			assert_eq!(recorder.estimate_encoded_size(), estimate);
			assert_eq!(second.storage(b"b").unwrap().as_deref(), Some(&b"two"[..]));
			second.finalize_nomt_recorder();
			let StorageProof::Nomt(proof) = recorder.drain_storage_proof() else { unreachable!() };
			assert_eq!(
				proof.reads,
				vec![
					(b"a".to_vec(), Some(b"one".to_vec())),
					(b"b".to_vec(), Some(b"two".to_vec()))
				]
			);
			assert_eq!(proof.witness.operations.reads.len(), 2);
		});
	}

	#[test]
	fn nomt_runtime_code_cache_tracks_overlay_changes_and_deletion() {
		use sp_core::storage::well_known_keys::CODE;

		let original = vec![1u8; 128 * 1024];
		let replacement = vec![2u8; 96 * 1024];
		with_backend(&[(CODE, &original)], |backend| {
			let InnerStateBackend::Nomt { db, .. } = &backend.inner else { unreachable!() };
			let child = |value| {
				let (_, tx) = backend.storage_root([(CODE, value)].into_iter(), StateVersion::V1);
				TestBackend::new_nomt_backend(
					RwLock::read_arc(ArcRwLockReadGuard::rwlock(db)),
					Some(vec![Arc::new(tx.nomt_transaction().transaction)]),
				)
			};
			let changed = child(Some(replacement.as_slice()));
			let removed = child(None);
			for (view, expected) in
				[(&backend, &original), (&changed, &replacement), (&backend, &original)]
			{
				assert_eq!(view.storage(CODE).unwrap().as_ref(), Some(expected));
				assert_eq!(view.storage_hash(CODE).unwrap(), Some(Blake2Hasher::hash(expected)));
				assert_eq!(removed.storage(CODE).unwrap(), None);
			}
			let recorder = ProofRecorder::<Blake2Hasher>::new(BackendType::Nomt);
			backend.inject_nomt_recorder(recorder.as_nomt_recorder());
			assert_eq!(backend.storage(CODE).unwrap(), Some(original.clone()));
			assert!(recorder.estimate_encoded_size() >= original.len());
		});
	}

	#[test]
	fn nomt_prefix_upper_bounds() {
		assert_eq!(prefix_end(&[]), None);
		assert_eq!(prefix_end(&[255]), None);
		assert_eq!(prefix_end(&[255, 255]), None);
		assert_eq!(prefix_end(&[1, 255]), Some(vec![2]));
		assert_eq!(prefix_end(&[1, 254]), Some(vec![1, 255]));
	}

	#[test]
	fn nomt_iteration_obeys_substrate_boundaries() {
		let entries: &[(&[u8], &[u8])] = &[
			(&[0], b"zero"),
			(&[1, 255], b"prefix"),
			(&[1, 255, 1], b"inside"),
			(&[2], b"outside"),
			(&[255], b"max"),
			(&[255, 255], b"max suffix"),
		];
		with_backend(entries, |backend| {
			assert_eq!(
				keys(&backend, IterArgs { prefix: Some(&[]), ..Default::default() }),
				entries.iter().map(|(key, _)| key.to_vec()).collect::<Vec<_>>()
			);
			assert_eq!(
				keys(&backend, IterArgs::default()),
				entries.iter().map(|(key, _)| key.to_vec()).collect::<Vec<_>>()
			);
			assert_eq!(backend.next_storage_key(&[]).unwrap(), Some(vec![0]));
			assert_eq!(backend.next_storage_key(&[1]).unwrap(), Some(vec![1, 255]));
			assert_eq!(backend.next_storage_key(&[255, 255]).unwrap(), None);
			assert_eq!(
				keys(&backend, IterArgs { prefix: Some(&[1, 255]), ..Default::default() }),
				vec![vec![1, 255], vec![1, 255, 1]]
			);
			assert_eq!(
				keys(&backend, IterArgs { prefix: Some(&[255]), ..Default::default() }),
				vec![vec![255], vec![255, 255]]
			);
			assert_eq!(
				keys(
					&backend,
					IterArgs {
						prefix: Some(&[1, 255]),
						start_at: Some(&[0]),
						start_at_exclusive: true,
						..Default::default()
					}
				),
				vec![vec![1, 255], vec![1, 255, 1]]
			);
			assert!(keys(
				&backend,
				IterArgs { prefix: Some(&[1, 255]), start_at: Some(&[2]), ..Default::default() }
			)
			.is_empty());
			assert_eq!(
				keys(
					&backend,
					IterArgs {
						prefix: Some(&[1, 255]),
						start_at: Some(&[1, 255]),
						start_at_exclusive: true,
						..Default::default()
					}
				),
				vec![vec![1, 255, 1]]
			);
		});
	}

	#[test]
	fn nomt_empty_stored_keys_are_rejected_without_changing_parent() {
		with_backend(&[(b"key", b"value")], |backend| {
			assert!(backend.storage(&[]).is_err());
			assert!(backend.storage_hash(&[]).is_err());
			assert!(backend.exists_storage(&[]).is_err());
			let parent_root = *backend.root();
			for value in [Some(b"forbidden".as_slice()), None] {
				let invalid = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
					backend.storage_root([(b"".as_slice(), value)].into_iter(), StateVersion::V1)
				}));
				assert!(invalid.is_err());
				assert_eq!(
					backend.storage_root(std::iter::empty(), StateVersion::V1).0,
					parent_root
				);
			}
			assert_eq!(backend.next_storage_key(&[]).unwrap(), Some(b"key".to_vec()));
			assert_eq!(
				keys(&backend, IterArgs { prefix: Some(&[]), ..Default::default() }),
				vec![b"key".to_vec()]
			);
			assert!(crate::prove_read_on_backend(backend, [b"".as_slice()]).is_err());
		});
	}

	#[test]
	fn nomt_value_hash_and_repeated_roots_use_immutable_parent() {
		with_backend(&[(b"key", b"value")], |backend| {
			assert_eq!(backend.storage_hash(b"key").unwrap(), Some(Blake2Hasher::hash(b"value")));
			assert_eq!(backend.storage_hash(b"missing").unwrap(), None);
			let parent_root = *backend.root();
			let (first, _) = backend.storage_root(
				[(b"key".as_slice(), Some(b"changed".as_slice()))].into_iter(),
				StateVersion::V1,
			);
			assert_ne!(first, parent_root);
			assert_eq!(backend.storage(b"key").unwrap(), Some(b"value".to_vec()));
			let (second, _) = backend.storage_root(
				[(b"key".as_slice(), Some(b"changed".as_slice()))].into_iter(),
				StateVersion::V1,
			);
			assert_eq!(first, second);
			assert_eq!(backend.storage_root(std::iter::empty(), StateVersion::V1).0, parent_root);
			backend.register_overlay_stats(&StateMachineStats::default());
			assert_eq!(backend.usage_info().reads.ops, 0);
		});
	}

	#[test]
	fn nomt_overlay_reads_and_iteration_keep_sibling_states_separate() {
		with_backend(&[(b"a", b"old a"), (b"b", b"old b"), (b"d", b"old d")], |backend| {
			let (_, left_transaction) = backend.storage_root(
				[(b"a".as_slice(), None), (b"c".as_slice(), Some(b"new c".as_slice()))].into_iter(),
				StateVersion::V1,
			);
			let (_, right_transaction) = backend.storage_root(
				[(b"b".as_slice(), None), (b"e".as_slice(), Some(b"new e".as_slice()))].into_iter(),
				StateVersion::V1,
			);
			let InnerStateBackend::Nomt { db, .. } = &backend.inner else { unreachable!() };
			// Cloning a cached transaction preserves the same immutable overlay.
			let left_clone = left_transaction.clone();
			assert_eq!(
				left_clone.nomt_transaction().transaction.root(),
				left_transaction.clone().nomt_transaction().transaction.root()
			);
			let left = TestBackend::new_nomt_backend(
				RwLock::read_arc(ArcRwLockReadGuard::rwlock(db)),
				Some(vec![Arc::new(left_transaction.nomt_transaction().transaction)]),
			);
			let right = TestBackend::new_nomt_backend(
				RwLock::read_arc(ArcRwLockReadGuard::rwlock(db)),
				Some(vec![Arc::new(right_transaction.nomt_transaction().transaction)]),
			);
			assert_eq!(left.storage(b"a").unwrap(), None);
			assert_eq!(right.storage(b"a").unwrap(), Some(b"old a".to_vec()));
			assert_eq!(left.storage(b"c").unwrap(), Some(b"new c".to_vec()));
			assert_eq!(right.storage(b"c").unwrap(), None);
			assert_eq!(
				keys(&left, IterArgs::default()),
				vec![b"b".to_vec(), b"c".to_vec(), b"d".to_vec()]
			);
			assert_eq!(
				keys(&right, IterArgs::default()),
				vec![b"a".to_vec(), b"d".to_vec(), b"e".to_vec()]
			);
			assert_eq!(
				keys(&backend, IterArgs::default()),
				vec![b"a".to_vec(), b"b".to_vec(), b"d".to_vec()]
			);
			assert_eq!(left.storage_root(std::iter::empty(), StateVersion::V1).0, *left.root());
			assert_ne!(left.root(), right.root());
		});
	}

	#[test]
	fn nomt_key_length_limit_is_enforced_before_reads_or_writes() {
		let longest = vec![42; nomt_core::trie::MAX_KEY_PATH_LEN];
		let too_long = vec![42; nomt_core::trie::MAX_KEY_PATH_LEN + 1];
		with_backend(&[(&longest, b"value")], |backend| {
			assert_eq!(backend.storage(&longest).unwrap(), Some(b"value".to_vec()));
			assert!(backend.storage(&too_long).is_err());
			assert!(backend.storage_hash(&too_long).is_err());
			assert!(backend.exists_storage(&too_long).is_err());
			assert!(backend.next_storage_key(&too_long).is_err());
			assert!(backend
				.raw_iter(IterArgs { prefix: Some(&too_long), ..Default::default() })
				.is_err());
			let parent_root = *backend.root();
			let invalid_write = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
				backend.storage_root(
					[(too_long.as_slice(), Some(b"forbidden".as_slice()))].into_iter(),
					StateVersion::V1,
				)
			}));
			assert!(invalid_write.is_err());
			assert_eq!(backend.storage_root(std::iter::empty(), StateVersion::V1).0, parent_root);
			assert_eq!(backend.storage(&longest).unwrap(), Some(b"value".to_vec()));
			// This is the proof-provider path used by RPCs: oversized public inputs
			// return an error before the proof recorder can be extracted.
			assert!(crate::prove_read_on_backend(backend, [&too_long]).is_err());
		});
	}

	#[test]
	fn nomt_externalities_transactions_append_and_limited_clear_work() {
		use codec::{Decode, Encode};
		use sp_externalities::Externalities;
		with_backend(&[(b"p:a", b"a"), (b"p:b", b"b"), (b"p:c", b"c"), (b"q", b"q")], |backend| {
			let mut overlay = crate::OverlayedChanges::default();
			let mut ext = crate::Ext::new(&mut overlay, &backend, None, StateVersion::V1);
			let initial_root = ext.storage_root();
			ext.storage_start_transaction();
			ext.place_storage(b"p:a".to_vec(), Some(b"modified".to_vec()));
			ext.storage_start_transaction();
			ext.place_storage(b"p:d".to_vec(), Some(b"new".to_vec()));
			ext.storage_rollback_transaction().unwrap();
			assert_eq!(ext.storage(b"p:d"), None);
			ext.storage_commit_transaction().unwrap();
			assert_eq!(ext.storage(b"p:a"), Some(b"modified".to_vec()));
			assert_ne!(ext.storage_root(), initial_root);
			ext.storage_append(b"items".to_vec(), 7u32.encode());
			ext.storage_append(b"items".to_vec(), 9u32.encode());
			let encoded = ext.storage(b"items").unwrap();
			assert_eq!(Vec::<u32>::decode(&mut &encoded[..]).unwrap(), vec![7, 9]);
			let mut cursor = None;
			let mut finished = false;
			for _ in 0..8 {
				let result = ext.clear_prefix(b"p:", Some(1), cursor.as_deref());
				cursor = result.maybe_cursor;
				if cursor.is_none() {
					finished = true;
					break;
				}
			}
			assert!(finished, "Limited prefix removal must make progress");
			assert_eq!(ext.storage(b"p:a"), None);
			assert_eq!(ext.storage(b"p:b"), None);
			assert_eq!(ext.storage(b"p:c"), None);
			assert_eq!(ext.storage(b"q"), Some(b"q".to_vec()));
			assert_eq!(ext.next_storage_key(b"items"), Some(b"q".to_vec()));
			let encoded_root = ext.storage_root();
			drop(ext);
			// Drain the cached transaction through the same API as block import.
			let (root, cached) = overlay.storage_root(&backend, StateVersion::V1);
			assert!(cached);
			assert_eq!(encoded_root, root.encode());
			let changes = overlay.drain_storage_changes(&backend, StateVersion::V1).unwrap();
			assert_eq!(changes.transaction_storage_root, root);
			let cloned = changes.transaction.clone().nomt_transaction().transaction;
			assert_eq!(cloned.root().into_inner(), root.0);
			assert_eq!(cloned.root(), changes.transaction.nomt_transaction().transaction.root());
		});
	}

	#[test]
	fn nomt_child_storage_and_unproven_ranges_fail_closed() {
		with_backend(&[(b"top", b"value")], |backend| {
			let child = ChildInfo::new_default(b"child");
			assert!(backend.child_storage(&child, b"key").is_err());
			assert!(backend.child_storage_hash(&child, b"key").is_err());
			assert!(backend.exists_child_storage(&child, b"key").is_err());
			assert!(backend.next_child_storage_key(&child, b"key").is_err());
			assert!(backend
				.raw_iter(IterArgs { child_info: Some(child), ..Default::default() })
				.is_err());
			let recorder = ProofRecorder::<Blake2Hasher>::new(BackendType::Nomt);
			backend.inject_nomt_recorder(recorder.as_nomt_recorder());
			assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(
				|| backend.raw_iter(IterArgs::default())
			))
			.is_err());
			assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(
				|| backend.next_storage_key(b"top")
			))
			.is_err());
			assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(
				|| backend.raw_iter(IterArgs { prefix: Some(b"to"), ..Default::default() })
			))
			.is_err());
			let mut empty = backend
				.raw_iter(IterArgs { prefix: Some(b"absent:"), ..Default::default() })
				.unwrap();
			assert!(empty.next_key(&backend).is_none());
			assert!(empty.was_complete());
			let proof = backend.get_recorder().unwrap().drain_storage_proof();
			let StorageProof::Nomt(proof) = proof else { unreachable!() };
			assert_eq!(proof.reads, vec![(b"absent:".to_vec(), None)]);
		});
	}

	#[test]
	fn wrapped_trie_records_the_same_dirty_keys_and_read_proofs_as_bare_trie() {
		let child = ChildInfo::new_default(b"child");
		let mut trie = crate::new_in_mem::<Blake2Hasher>();
		trie.insert(
			[
				(None, vec![(b"top".to_vec(), Some(vec![1; 64]))]),
				(Some(child.clone()), vec![(b"nested".to_vec(), Some(vec![2; 64]))]),
			],
			StateVersion::V1,
		);
		let wrapped = TestBackend::new_trie_backend(trie.clone());
		let delta = || {
			let mut changes = crate::OverlayedChanges::<Blake2Hasher>::default();
			changes.set_storage(b"top".to_vec(), None);
			changes.set_child_storage(&child, b"nested".to_vec(), None);
			changes
		};
		let bare = TrieBackendBuilder::wrap(&trie).with_recorder(Default::default()).build();
		let recorded = StateBackendBuilder::new_with_recorder(&wrapped);
		delta().record_proof_for_dirty_keys(&bare, StateVersion::V1);
		delta().record_proof_for_dirty_keys(&recorded, StateVersion::V1);
		let expected = bare.extract_proof().expect("Bare trie was built with a recorder; qed");
		let actual = recorded
			.get_recorder()
			.expect("Wrapped trie was built with a recorder; qed")
			.drain_storage_proof();
		assert!(!expected.is_empty());
		assert_eq!(actual, StorageProof::Trie(expected));
		let keys = [b"top".as_slice(), b"missing".as_slice()];
		assert_eq!(
			crate::prove_read(trie, keys).expect("In-memory trie contains the requested data; qed"),
			crate::prove_read(wrapped, keys).expect("Wrapped trie has the same storage; qed")
		);
	}

	#[test]
	fn nomt_point_proof_cannot_be_used_as_a_trie_proof() {
		with_backend(&[(b"present", b"value")], |backend| {
			let parent = *backend.root();
			let keys = [b"present".as_slice(), b"missing".as_slice()];
			let proof = crate::prove_read(backend, keys)
				.expect("Both point queries are supported by the NOMT backend; qed");
			assert!(
				crate::read_proof_check::<Blake2Hasher, _>(parent, proof.clone(), keys).is_err()
			);
			assert!(matches!(
				proof.into_compact_proof::<Blake2Hasher>(parent),
				Ok(crate::CompactProof::Nomt(_))
			));
		});
	}

	#[test]
	fn nomt_dirty_key_proof_uses_parent_before_root_is_requested() {
		with_backend(&[(b"deleted", b"old")], |backend| {
			let parent = *backend.root();
			let recorder = ProofRecorder::<Blake2Hasher>::new(BackendType::Nomt);
			backend.inject_nomt_recorder(recorder.as_nomt_recorder());
			let mut overlay = crate::OverlayedChanges::default();
			// Bypass Ext::place_storage so only dirty-key estimation can record these paths.
			overlay.set_storage(b"deleted".to_vec(), None);
			overlay.set_storage(b"new".to_vec(), Some(b"new value".to_vec()));
			overlay.record_proof_for_dirty_keys(&backend, StateVersion::V1);
			assert!(!overlay.has_estimation_trie());
			overlay.set_storage(b"new".to_vec(), Some(b"changed".to_vec()));
			overlay.record_proof_for_dirty_keys(&backend, StateVersion::V1);
			assert_eq!(*backend.root(), parent);
			let proof = backend
				.get_recorder()
				.expect("Recorder was injected before proof estimation; qed")
				.drain_storage_proof();
			let crate::CompactProof::Nomt(compact) = proof
				.into_compact_proof::<Blake2Hasher>(parent)
				.expect("The two dirty keys have authenticated parent paths; qed")
			else {
				panic!("Expected NOMT proof");
			};
			assert_eq!(
				compact.values,
				vec![(b"deleted".to_vec(), Some(b"old".to_vec())), (b"new".to_vec(), None)]
			);
		});
	}

	#[test]
	fn nomt_read_only_proof_authenticates_membership_and_absence() {
		with_backend(&[(b"present", b"value")], |backend| {
			let root = *backend.root();
			let recorder = ProofRecorder::<Blake2Hasher>::new(BackendType::Nomt);
			backend.inject_nomt_recorder(recorder.as_nomt_recorder());
			recorder.start_transaction();
			recorder.start_transaction();
			assert!(backend.exists_storage(b"present").unwrap());
			recorder.rollback_transaction().unwrap();
			assert_eq!(
				backend.storage_hash(b"present").unwrap(),
				Some(Blake2Hasher::hash(b"value"))
			);
			assert_eq!(backend.storage(b"missing").unwrap(), None);
			recorder.commit_transaction().unwrap();
			let StorageProof::Nomt(proof) = backend.get_recorder().unwrap().drain_storage_proof()
			else {
				panic!("Expected NOMT witness");
			};
			assert_eq!(
				proof.reads,
				vec![(b"missing".to_vec(), None), (b"present".to_vec(), Some(b"value".to_vec()))]
			);
			assert_eq!(proof.witness.operations.reads.len(), 2);
			assert!(proof.witness.operations.writes.is_empty());
			for read in &proof.witness.operations.reads {
				let path = &proof.witness.path_proofs[read.path_index as usize];
				let verified =
					path.inner.verify::<Blake3Hasher>(&path.path.path(), root.into()).unwrap();
				if let Some(value_hash) = read.value {
					assert!(verified.confirm_value::<Blake3Hasher>(&read.key, value_hash).unwrap());
				} else {
					assert!(verified.confirm_nonexistence(&read.key).unwrap());
				}
			}
		});
	}

	#[test]
	fn nomt_compact_proof_covers_write_paths_and_reads_after_root() {
		use nomt_core::{
			hasher::ValueHasher,
			proof::{verify_multi_proof, verify_multi_proof_update},
		};
		with_backend(
			&[(b"write", b"old"), (b"late", b"read-later"), (b"rollback", b"retain")],
			|backend| {
				let parent = *backend.root();
				let recorder = ProofRecorder::<Blake2Hasher>::new(BackendType::Nomt);
				assert_eq!(
					sp_trie::ProofSizeProvider::estimate_encoded_size(&recorder),
					crate::MAX_NOMT_PROOF_BYTES
				);
				assert!(recorder.estimate_encoded_size() < crate::MAX_NOMT_PROOF_BYTES);
				backend.inject_nomt_recorder(recorder.as_nomt_recorder());
				recorder.start_transaction();
				assert_eq!(backend.storage(b"rollback").unwrap(), Some(b"retain".to_vec()));
				recorder.rollback_transaction().unwrap();
				let (root, _) = backend.storage_root(
					[
						(b"write".as_slice(), Some(b"new".as_slice())),
						(b"insert".as_slice(), Some(b"created".as_slice())),
					]
					.into_iter(),
					StateVersion::V1,
				);
				assert_eq!(backend.storage(b"late").unwrap(), Some(b"read-later".to_vec()));
				backend.finalize_nomt_recorder();
				let proof = recorder.drain_storage_proof();
				let crate::CompactProof::Nomt(compact) =
					proof.into_compact_proof::<Blake2Hasher>(parent).unwrap()
				else {
					unreachable!()
				};
				assert_eq!(
					compact.values,
					vec![
						(b"insert".to_vec(), None),
						(b"late".to_vec(), Some(b"read-later".to_vec())),
						(b"rollback".to_vec(), Some(b"retain".to_vec())),
						(b"write".to_vec(), Some(b"old".to_vec())),
					]
				);
				let verified =
					verify_multi_proof::<Blake3Hasher>(&compact.proof, parent.into()).unwrap();
				let result = verify_multi_proof_update::<Blake3Hasher>(
					&verified,
					vec![
						(b"insert".to_vec(), Some(Blake3Hasher::hash_value(b"created"))),
						(b"write".to_vec(), Some(Blake3Hasher::hash_value(b"new"))),
					],
				)
				.unwrap();
				assert_eq!(result, <[u8; 32]>::from(root));
			},
		);
	}

	#[test]
	fn nomt_compact_codec_rejects_bad_versions_order_and_resource_lengths() {
		use crate::{NomtCompactProof, MAX_NOMT_PROOF_BYTES, NOMT_COMPACT_PROOF_VERSION};
		with_backend(&[(b"present", b"value"), (b"empty", b"")], |backend| {
			let parent = *backend.root();
			let proving = StateBackendBuilder::new_with_recorder(&backend);
			proving.storage(b"present").unwrap();
			proving.storage(b"absent").unwrap();
			assert_eq!(proving.storage(b"empty").unwrap(), Some(Vec::new()));
			let proof = proving.get_recorder().unwrap().drain_storage_proof();
			let mut corrupt = proof.clone();
			let StorageProof::Nomt(ref mut corrupt_inner) = corrupt else { unreachable!() };
			corrupt_inner.reads[1].1 = None;
			assert!(corrupt.into_compact_proof::<Blake2Hasher>(parent).is_err());
			assert!(proof.clone().into_compact_proof::<Blake2Hasher>([42u8; 32].into()).is_err());
			let crate::CompactProof::Nomt(compact) =
				proof.into_compact_proof::<Blake2Hasher>(parent).unwrap()
			else {
				unreachable!()
			};
			let encoded = compact.encode();
			let decoded = NomtCompactProof::decode(&mut &encoded[..]).unwrap();
			assert_eq!(decoded.values, compact.values);
			assert_eq!(decoded.proof, compact.proof);
			let mut bad_version = encoded.clone();
			bad_version[0] = NOMT_COMPACT_PROOF_VERSION + 1;
			assert!(NomtCompactProof::decode(&mut &bad_version[..]).is_err());
			let mut unsorted = compact.clone();
			unsorted.values.reverse();
			assert!(NomtCompactProof::decode(&mut &unsorted.encode()[..]).is_err());
			let mut duplicate = compact.clone();
			duplicate.values.insert(0, duplicate.values[0].clone());
			assert!(NomtCompactProof::decode(&mut &duplicate.encode()[..]).is_err());
			let mut oversized = compact.clone();
			oversized.values[0].1 = Some(vec![0; MAX_NOMT_PROOF_BYTES]);
			assert!(NomtCompactProof::decode(&mut &oversized.encode()[..]).is_err());
			// An impossible nested vector length must fail before trying to allocate it.
			let mut huge_length = vec![NOMT_COMPACT_PROOF_VERSION];
			huge_length.extend(codec::Compact(u32::MAX).encode());
			assert!(NomtCompactProof::decode(&mut &huge_length[..]).is_err());
		});
	}

	#[test]
	fn nomt_compact_codec_bounds_recursive_bisections_before_verification() {
		use nomt_core::{
			proof::{MultiPathProof, MultiProof, PathProofTerminal},
			trie::LeafData,
		};
		fn comb(branches: usize) -> crate::NomtCompactProof {
			let mut keys = vec![(vec![0; 17], branches as u16)];
			for index in 0..branches {
				let mut key = vec![0; 17];
				key[index / 8] = 1 << (7 - index % 8);
				keys.push((key, (index + 1) as u16));
			}
			keys.sort();
			crate::NomtCompactProof {
				version: crate::NOMT_COMPACT_PROOF_VERSION,
				proof: MultiProof {
					paths: keys
						.into_iter()
						.map(|(key_path, depth)| MultiPathProof {
							terminal: PathProofTerminal::Leaf(LeafData {
								key_path,
								value_hash: [0; 32],
								collision: false,
							}),
							depth,
						})
						.collect(),
					sibling_chunks: vec![],
				},
				values: vec![],
			}
		}
		assert!(comb(128).validate_shape().is_ok());
		let too_deep = comb(129);
		assert!(too_deep.validate_shape().is_err());
		assert!(crate::NomtCompactProof::decode(&mut &too_deep.encode()[..]).is_err());
	}

	#[test]
	fn nomt_parallel_multi_key_proofs_preserve_values_and_path_indexes() {
		use nomt_core::hasher::ValueHasher;
		use rand::{seq::SliceRandom, SeedableRng};

		fn account_key(index: u32) -> Vec<u8> {
			let account = sp_crypto_hashing::blake2_256(&index.to_le_bytes());
			let mut key = sp_crypto_hashing::twox_128(b"System").to_vec();
			key.extend(sp_crypto_hashing::twox_128(b"Account"));
			key.extend(sp_crypto_hashing::blake2_128(&account));
			key.extend(account);
			key
		}
		// Account keys share a long trie prefix; unrelated pallet keys populate the
		// other worker subtries. Membership and absence must be paired to their own
		// terminal proof regardless of the order in which workers finish.
		let entries: Vec<_> = (0..64u32)
			.map(|index| {
				let key = if index < 32 {
					account_key(index)
				} else {
					let mut key =
						sp_crypto_hashing::twox_128(format!("Pallet{index}").as_bytes()).to_vec();
					key.extend(sp_crypto_hashing::twox_128(b"Storage"));
					key
				};
				(key, vec![index as u8; 40 + index as usize % 3])
			})
			.collect();
		let borrowed: Vec<_> =
			entries.iter().map(|(key, value)| (key.as_slice(), value.as_slice())).collect();
		with_backend_concurrency(&borrowed, 4, |backend| {
			let root = *backend.root();
			let mut expected: BTreeMap<Vec<u8>, Option<Vec<u8>>> = [0, 7, 31, 32, 47, 63]
				.into_iter()
				.map(|index| {
					let (key, value) = &entries[index];
					(key.clone(), Some(value.clone()))
				})
				.collect();
			expected.insert(b"enomt:missing".to_vec(), None);
			expected.insert(vec![255; 32], None);
			expected.insert(account_key(100), None);
			for seed in 0..12 {
				let proving = StateBackendBuilder::new_with_recorder(&backend);
				let mut queries: Vec<_> = expected.keys().cloned().collect();
				queries.shuffle(&mut rand::rngs::StdRng::seed_from_u64(seed));
				for key in &queries {
					assert_eq!(
						proving.storage(key).unwrap(),
						expected[key],
						"seed={seed}, key={key:?}"
					);
				}
				let StorageProof::Nomt(proof) =
					proving.get_recorder().unwrap().drain_storage_proof()
				else {
					panic!("Expected NOMT witness");
				};
				assert_eq!(proof.witness.operations.reads.len(), expected.len());
				assert!(proof.witness.operations.writes.is_empty());
				assert_eq!(proof.reads, expected.clone().into_iter().collect::<Vec<_>>());
				let mut seen = std::collections::BTreeSet::new();
				for read in &proof.witness.operations.reads {
					assert!(seen.insert(read.key.clone()), "Duplicate read operation");
					let expected_value = expected.get(&read.key).expect("Unexpected witnessed key");
					assert_eq!(
						read.value,
						expected_value.as_ref().map(|value| Blake3Hasher::hash_value(value)),
						"Wrong witnessed value, seed={seed}, key={:?}",
						read.key
					);
					let path = proof
						.witness
						.path_proofs
						.get(read.path_index as usize)
						.expect("Invalid path index");
					let verified =
						path.inner.verify::<Blake3Hasher>(&path.path.path(), root.into()).unwrap();
					match read.value {
						Some(value_hash) => assert!(
							verified.confirm_value::<Blake3Hasher>(&read.key, value_hash).unwrap(),
							"Membership attached to wrong path, seed={seed}"
						),
						None => assert!(
							verified.confirm_nonexistence(&read.key).unwrap(),
							"Absence attached to wrong path, seed={seed}"
						),
					}
				}
				let crate::CompactProof::Nomt(compact) =
					StorageProof::Nomt(proof).into_compact_proof::<Blake2Hasher>(root).unwrap()
				else {
					unreachable!()
				};
				assert_eq!(compact.values, expected.clone().into_iter().collect::<Vec<_>>());
			}
		});
	}
}
