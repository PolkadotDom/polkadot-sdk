use super::{
	to_meta_key, CommitSet, Error, Hash, IsPruned, LastCanonicalized, MetaDb, NomtOverlay,
	PruningMode, StateDbError,
};
use codec::{Decode, Encode};
use nomt::{hasher::Blake3Hasher, KeyReadWrite, Nomt, SessionParams, WitnessMode};
use parking_lot::{ArcMutexGuard, Mutex, RawMutex};
use sp_database::NomtChanges;
use std::{
	collections::{HashMap, VecDeque},
	sync::Arc,
};

const OVERLAY_JOURNAL: &[u8] = b"overlay_journal";
pub(crate) const LAST_CANONICAL: &[u8] = b"last_canonical";
const MAX_BLOCKS_PER_LEVEL: u64 = 32;

fn to_journal_key(block: u64, index: u64) -> Vec<u8> {
	to_meta_key(OVERLAY_JOURNAL, &(block, index))
}

#[cfg(test)]
mod tests {
	use super::*;
	type BlockHash = [u8; 32];
	type State = StateDb<BlockHash, Vec<u8>>;
	#[derive(Default)]
	struct MemoryMeta(HashMap<Vec<u8>, Vec<u8>>);
	impl MetaDb for MemoryMeta {
		type Error = std::io::Error;
		fn get_meta(&self, key: &[u8]) -> Result<Option<Vec<u8>>, Self::Error> {
			Ok(self.0.get(key).cloned())
		}
	}
	impl MemoryMeta {
		fn commit(&mut self, commit: CommitSet<Vec<u8>>) {
			for (k, v) in commit.meta.inserted {
				self.0.insert(k, v);
			}
			for k in commit.meta.deleted {
				self.0.remove(&k);
			}
		}
	}
	fn hash(n: u8) -> BlockHash {
		[n; 32]
	}
	fn database() -> (tempfile::TempDir, Nomt<Blake3Hasher>) {
		let dir = tempfile::tempdir().unwrap();
		let mut options = nomt::Options::new();
		options.path(dir.path().join("nomt"));
		options.hashtable_buckets(1_024);
		(dir, Nomt::open(options).unwrap())
	}
	fn overlay(nomt: &Nomt<Blake3Hasher>, ancestors: &[Arc<NomtOverlay>], key: u8) -> NomtOverlay {
		let params = SessionParams::default()
			.witness_mode(WitnessMode::disabled())
			.overlay(ancestors.iter().map(|o| o.as_ref()))
			.unwrap();
		nomt.begin_session(params)
			.finish(vec![(vec![key], KeyReadWrite::Write(Some(vec![key])))])
			.unwrap()
			.into_overlay()
	}
	fn init(nomt: &Nomt<Blake3Hasher>) -> (State, MemoryMeta) {
		let mut meta = MemoryMeta::default();
		let mut state = State::new(PruningMode::blocks_pruning(8), &meta, nomt).unwrap();
		assert!(state.is_empty());
		meta.commit(state.insert_block(&hash(0), 0, &hash(255), overlay(nomt, &[], 0)).unwrap());
		assert!(!state.is_empty());
		canonicalize(&mut state, &mut meta, nomt, 0);
		assert!(!state.is_empty());
		(state, meta)
	}
	fn canonicalize(state: &mut State, meta: &mut MemoryMeta, nomt: &Nomt<Blake3Hasher>, h: u8) {
		let (changes, commit) = state
			.canonicalize_block(&hash(h), state.canonicalization_lock.clone().lock_arc())
			.unwrap();
		Arc::try_unwrap(changes.overlay).ok().unwrap().commit(nomt).unwrap();
		meta.commit(commit);
	}
	fn insert(
		state: &mut State,
		meta: &mut MemoryMeta,
		nomt: &Nomt<Blake3Hasher>,
		h: u8,
		n: u64,
		p: u8,
	) -> [u8; 32] {
		let ancestors = state.overlays(&hash(p)).unwrap();
		let overlay = overlay(nomt, &ancestors, h);
		let root = overlay.root().into_inner();
		meta.commit(state.insert_block(&hash(h), n, &hash(p), overlay).unwrap());
		root
	}
	#[test]
	fn restart_retains_ancestry_for_both_siblings() {
		let (_dir, nomt) = database();
		let (mut state, mut meta) = init(&nomt);
		insert(&mut state, &mut meta, &nomt, 1, 1, 0);
		let first = insert(&mut state, &mut meta, &nomt, 2, 2, 1);
		let second = insert(&mut state, &mut meta, &nomt, 3, 2, 1);
		let child = insert(&mut state, &mut meta, &nomt, 4, 3, 3);
		drop(state);
		let state = State::new(PruningMode::blocks_pruning(8), &meta, &nomt).unwrap();
		for (h, root, count) in [(2, first, 2), (3, second, 2), (4, child, 3)] {
			let ancestors = state.overlays(&hash(h)).unwrap();
			assert_eq!(ancestors.len(), count);
			assert_eq!(ancestors[0].root().into_inner(), root);
		}
	}
	#[test]
	fn rejects_invalid_parent_height_and_bounds_siblings() {
		let (_dir, nomt) = database();
		let (mut state, mut meta) = init(&nomt);
		for h in 1..=32 {
			insert(&mut state, &mut meta, &nomt, h, 1, 0);
		}
		assert!(matches!(
			state.insert_block(&hash(33), 1, &hash(0), overlay(&nomt, &[], 33)),
			Err(StateDbError::TooManySiblingBlocks { number: 1 })
		));
		insert(&mut state, &mut meta, &nomt, 40, 2, 1);
		assert!(matches!(
			state.insert_block(&hash(41), 3, &hash(1), overlay(&nomt, &[], 41)),
			Err(StateDbError::InvalidParent)
		));
		assert_eq!(state.levels[0].blocks.len(), 32);
	}
	#[test]
	fn canonicalization_is_checked_before_mutation_and_removes_descendants() {
		let (_dir, nomt) = database();
		let (mut state, mut meta) = init(&nomt);
		insert(&mut state, &mut meta, &nomt, 1, 1, 0);
		insert(&mut state, &mut meta, &nomt, 2, 1, 0);
		insert(&mut state, &mut meta, &nomt, 3, 2, 2);
		assert!(state
			.canonicalize_block(&hash(99), state.canonicalization_lock.clone().lock_arc())
			.is_err());
		assert_eq!(state.levels[0].blocks.len(), 2);
		state.pin(&hash(0), 0).unwrap();
		assert!(matches!(
			state.canonicalize_block(&hash(1), state.canonicalization_lock.clone().lock_arc()),
			Err(StateDbError::BlockUnavailable)
		));
		state.unpin(&hash(0));
		canonicalize(&mut state, &mut meta, &nomt, 1);
		assert_eq!(state.is_pruned(&hash(2), 1), IsPruned::Pruned);
		assert_eq!(state.is_pruned(&hash(3), 2), IsPruned::Pruned);
		assert!(state.overlays(&hash(3)).is_err());
		assert!(state.levels.is_empty());
		drop(state);
		let state = State::new(PruningMode::blocks_pruning(8), &meta, &nomt).unwrap();
		assert!(state.levels.is_empty());
	}

	#[test]
	fn remove_and_revert_keep_the_journal_consistent() {
		let (_dir, nomt) = database();
		let (mut state, mut meta) = init(&nomt);
		insert(&mut state, &mut meta, &nomt, 1, 1, 0);
		insert(&mut state, &mut meta, &nomt, 2, 2, 1);
		insert(&mut state, &mut meta, &nomt, 3, 2, 1);
		assert!(state.remove(&hash(1)).is_none());
		meta.commit(state.remove(&hash(2)).unwrap());
		insert(&mut state, &mut meta, &nomt, 4, 2, 1);
		assert_eq!(state.levels[1].blocks[1].journal_index, 0);
		meta.commit(state.revert_one().unwrap());
		state.pin(&hash(1), 1).unwrap();
		assert!(state.revert_one().is_none());
		state.unpin(&hash(1));
		meta.commit(state.revert_one().unwrap());
		drop(state);
		let state = State::new(PruningMode::blocks_pruning(8), &meta, &nomt).unwrap();
		assert!(state.levels.is_empty());
	}

	#[test]
	fn restart_rejects_a_journal_root_mismatch() {
		let (_dir, nomt) = database();
		let (mut state, mut meta) = init(&nomt);
		insert(&mut state, &mut meta, &nomt, 1, 1, 0);
		drop(state);
		let key = to_journal_key(1, 0);
		let mut record: JournalRecord<BlockHash> =
			Decode::decode(&mut meta.0[&key].as_slice()).unwrap();
		record.root = [99; 32];
		meta.0.insert(key, record.encode());
		assert!(State::new(PruningMode::blocks_pruning(8), &meta, &nomt).is_err());
	}
}

pub struct StateDb<BlockHash: Hash, Key: Hash> {
	pub(super) mode: PruningMode,
	last_canonicalized: Option<(BlockHash, u64)>,
	levels: VecDeque<OverlayLevel<BlockHash>>,
	parents: HashMap<BlockHash, BlockHash>,
	pinned: HashMap<BlockHash, usize>,
	pub(super) canonicalization_lock: Arc<Mutex<()>>,
	_phantom: core::marker::PhantomData<(BlockHash, Key)>,
}

struct OverlayLevel<BlockHash: Hash> {
	blocks: Vec<BlockOverlay<BlockHash>>,
	used_indices: u64, // Bitmask of available journal indices.
}

impl<BlockHash: Hash> OverlayLevel<BlockHash> {
	fn push(&mut self, overlay: BlockOverlay<BlockHash>) {
		self.used_indices |= 1 << overlay.journal_index;
		self.blocks.push(overlay)
	}

	fn available_index(&self) -> u64 {
		self.used_indices.trailing_ones() as u64
	}

	fn remove(&mut self, index: usize) -> BlockOverlay<BlockHash> {
		self.used_indices &= !(1 << self.blocks[index].journal_index);
		self.blocks.remove(index)
	}

	fn new() -> OverlayLevel<BlockHash> {
		OverlayLevel { blocks: Vec::new(), used_indices: 0 }
	}
}

struct BlockOverlay<BlockHash: Hash> {
	hash: BlockHash,
	journal_index: u64,
	journal_key: Vec<u8>,
	overlay: Arc<NomtOverlay>,
}

#[derive(Encode, Decode)]
struct JournalRecord<BlockHash: Hash> {
	hash: BlockHash,
	parent_hash: BlockHash,
	root: [u8; 32],
	changes: Vec<(Vec<u8>, Option<Vec<u8>>)>,
}

impl<BlockHash: Hash, Key: Hash> StateDb<BlockHash, Key> {
	pub(super) fn new<D: MetaDb>(
		mode: PruningMode,
		db: &D,
		nomt: &Nomt<Blake3Hasher>,
	) -> Result<Self, Error<D::Error>> {
		let last_canonicalized =
			db.get_meta(&to_meta_key(LAST_CANONICAL, &())).map_err(Error::Db)?;
		let last_canonicalized = last_canonicalized
			.map(|buffer| <(BlockHash, u64)>::decode(&mut buffer.as_slice()))
			.transpose()?;

		let mut levels = VecDeque::new();
		let mut parents = HashMap::new();
		if let Some((ref hash, mut block)) = last_canonicalized {
			// read the journal
			log::info!("Reading uncanonicalized journal #{} ({:?})", block, hash);
			let mut total: u64 = 0;
			block += 1;

			let mut overlays_map = HashMap::<BlockHash, Vec<Arc<NomtOverlay>>>::new();

			loop {
				let mut level = OverlayLevel::new();
				for index in 0..MAX_BLOCKS_PER_LEVEL {
					let journal_key = to_journal_key(block, index);
					if let Some(record) = db.get_meta(&journal_key).map_err(Error::Db)? {
						let record: JournalRecord<BlockHash> =
							Decode::decode(&mut record.as_slice())?;
						if parents.contains_key(&record.hash)
							|| (block == last_canonicalized.as_ref().unwrap().1 + 1
								&& &record.parent_hash != hash)
							|| (block > last_canonicalized.as_ref().unwrap().1 + 1
								&& !levels.back().map_or(false, |l: &OverlayLevel<BlockHash>| {
									l.blocks.iter().any(|b| b.hash == record.parent_hash)
								})) {
							return Err(StateDbError::Metadata(
								"Invalid NOMT journal ancestry".into(),
							)
							.into());
						}

						let mut params =
							SessionParams::default().witness_mode(WitnessMode::disabled());

						if let Some(prev_overlays) = overlays_map.get(&record.parent_hash) {
							params = params
								.overlay(prev_overlays.iter().rev().map(|o| o.as_ref()))
								.map_err(|e| {
									StateDbError::Metadata(format!("Invalid NOMT overlay: {e:?}"))
								})?;
						}

						let session = nomt.begin_session(params);

						let mut actual_access: Vec<_> = record
							.changes
							.iter()
							.cloned()
							.map(|(key, maybe_val)| (key, KeyReadWrite::Write(maybe_val)))
							.collect();
						actual_access.sort_by(|(k1, _), (k2, _)| k1.cmp(k2));

						let finished = session.finish(actual_access).map_err(|e| {
							StateDbError::Metadata(format!("NOMT journal replay: {e}"))
						})?;
						if finished.root().into_inner() != record.root {
							return Err(StateDbError::Metadata(
								"NOMT journal root mismatch".into(),
							)
							.into());
						}

						let overlay = Arc::new(finished.into_overlay());

						let block_overlay = BlockOverlay {
							hash: record.hash.clone(),
							journal_index: index,
							journal_key,
							overlay: overlay.clone(),
						};

						let mut overlay_chain =
							overlays_map.get(&record.parent_hash).cloned().unwrap_or_default();
						overlay_chain.push(overlay);
						overlays_map.insert(record.hash.clone(), overlay_chain);

						level.push(block_overlay);
						parents.insert(record.hash, record.parent_hash);
						total += 1;
					}
				}
				if level.blocks.is_empty() {
					break;
				}
				levels.push_back(level);
				block += 1;
			}
			log::info!("Finished reading uncanonicalized journal, {} entries", total);
		}

		Ok(Self {
			mode,
			levels,
			parents,
			pinned: HashMap::new(),
			last_canonicalized,
			canonicalization_lock: Arc::new(Mutex::new(())),
			_phantom: core::marker::PhantomData::default(),
		})
	}

	pub(super) fn insert_block(
		&mut self,
		hash: &BlockHash,
		number: u64,
		parent_hash: &BlockHash,
		overlay: NomtOverlay,
	) -> Result<CommitSet<Key>, StateDbError> {
		let mut commit = CommitSet::default();
		let front_block_number = self.front_block_number();

		if self.parents.contains_key(hash)
			|| self.last_canonicalized.as_ref().map_or(false, |(h, _)| h == hash)
		{
			return Err(StateDbError::BlockAlreadyExists);
		}
		if self.last_canonicalized.is_none() && number != 0 && self.levels.is_empty() {
			return Err(StateDbError::InvalidBlockNumber);
		}
		{
			if number < front_block_number || number > front_block_number + self.levels.len() as u64
			{
				return Err(StateDbError::InvalidBlockNumber);
			}

			if number == front_block_number && self.last_canonicalized.is_some() {
				if !self
					.last_canonicalized
					.as_ref()
					.map_or(false, |&(ref h, n)| h == parent_hash && n == number - 1)
				{
					return Err(StateDbError::InvalidParent);
				}
			} else if number > front_block_number
				&& !self
					.levels
					.get((number - front_block_number - 1) as usize)
					.map_or(false, |level| level.blocks.iter().any(|b| &b.hash == parent_hash))
			{
				return Err(StateDbError::InvalidParent);
			}
		}

		let level = if self.levels.is_empty()
			|| number == front_block_number + self.levels.len() as u64
		{
			self.levels.push_back(OverlayLevel::new());
			self.levels.back_mut().expect("can't be empty after insertion; qed")
		} else {
			self.levels.get_mut((number - front_block_number) as usize)
				.expect("number is [front_block_number .. front_block_number + levels.len()) is asserted in precondition; qed")
		};

		let index = level.available_index();
		if index >= MAX_BLOCKS_PER_LEVEL {
			return Err(StateDbError::TooManySiblingBlocks { number });
		}
		self.parents.insert(hash.clone(), parent_hash.clone());
		let journal_key = to_journal_key(number, index);

		let journal_record = JournalRecord {
			hash: hash.clone(),
			parent_hash: parent_hash.clone(),
			root: overlay.root().into_inner(),
			changes: overlay.changes(),
		};
		commit.meta.inserted.push((journal_key.clone(), journal_record.encode()));

		let overlay = BlockOverlay {
			hash: hash.clone(),
			journal_index: index,
			journal_key,
			overlay: Arc::new(overlay),
		};
		level.push(overlay);

		Ok(commit)
	}

	fn front_block_number(&self) -> u64 {
		self.last_canonicalized.as_ref().map(|&(_, n)| n + 1).unwrap_or(0)
	}

	pub(super) fn canonicalize_block(
		&mut self,
		hash: &BlockHash,
		guard: ArcMutexGuard<RawMutex, ()>,
	) -> Result<(NomtChanges, CommitSet<Key>), StateDbError> {
		let mut commit = CommitSet::default();

		let Some(level) = self.levels.front() else { return Err(StateDbError::InvalidBlock) };

		// Ensure that the blocks that need to be canonicalized are present within the front level.
		if !level.blocks.iter().any(|block_overlay| &block_overlay.hash == hash) {
			return Err(StateDbError::InvalidBlock);
		}
		// Explicit pins keep their state and descendants addressable. Delay pruning until
		// all pins are released; sessions additionally own the NOMT database read guard.
		if !self.pinned.is_empty() {
			return Err(StateDbError::BlockUnavailable);
		}
		let level = self.levels.pop_front().expect("front checked above");

		let mut discarded_journals = Vec::new();

		let mut canonicalized_overlay = None;

		for overlay in level.blocks.into_iter() {
			discarded_journals.push(overlay.journal_key.clone());

			if hash == &overlay.hash {
				self.parents.remove(&overlay.hash);
				canonicalized_overlay = Some(overlay);
			} else {
				self.parents.remove(&overlay.hash);

				// Discard this overlay and all following blocks
				self.discard_journals(0, &mut discarded_journals, &overlay.hash);
			}
		}
		commit.meta.deleted.append(&mut discarded_journals);

		let number = self.front_block_number();
		let canonicalized = (hash.clone(), number);
		commit
			.meta
			.inserted
			.push((to_meta_key(LAST_CANONICAL, &()), canonicalized.encode()));

		self.last_canonicalized = Some(canonicalized);
		while self.levels.back().map_or(false, |level| level.blocks.is_empty()) {
			self.levels.pop_back();
		}
		// UNWRAP: It has already been confirmed that the overlay is present.
		Ok((
			NomtChanges {
				overlay: canonicalized_overlay.unwrap().overlay,
				_canonicalization_guard: guard,
			},
			commit,
		))
	}

	fn discard_journals(
		&mut self,
		level_index: usize,
		discarded_journals: &mut Vec<Vec<u8>>,
		hash: &BlockHash,
	) {
		let mut removed = Vec::new();
		if let Some(level) = self.levels.get_mut(level_index) {
			for i in (0..level.blocks.len()).rev() {
				if self.parents.get(&level.blocks[i].hash) == Some(hash) {
					removed.push(level.remove(i));
				}
			}
		}
		for overlay in removed {
			self.parents.remove(&overlay.hash);
			discarded_journals.push(overlay.journal_key);
			self.discard_journals(level_index + 1, discarded_journals, &overlay.hash);
		}
	}

	pub(super) fn last_canonicalized(&self) -> LastCanonicalized {
		self.last_canonicalized
			.as_ref()
			.map(|&(_, n)| LastCanonicalized::Block(n))
			.unwrap_or(LastCanonicalized::None)
	}

	pub(super) fn is_empty(&self) -> bool {
		self.last_canonicalized.is_none() && self.parents.is_empty()
	}

	pub(super) fn is_pruned(&self, hash: &BlockHash, number: u64) -> IsPruned {
		let Some((last_canonicalized_hash, last_canonicalized_number)) =
			self.last_canonicalized.as_ref()
		else {
			return if self.parents.contains_key(hash) {
				IsPruned::NotPruned
			} else {
				IsPruned::Pruned
			};
		};

		if number < *last_canonicalized_number {
			IsPruned::Pruned
		} else if (&number == last_canonicalized_number && hash == last_canonicalized_hash)
			|| self.parents.contains_key(hash)
		{
			IsPruned::NotPruned
		} else {
			IsPruned::Pruned
		}
	}

	pub fn wait_for_canonicalization(&self) {
		if self.canonicalization_lock.is_locked() {
			let _guard = self.canonicalization_lock.lock();
		}
	}

	pub fn pin(&mut self, hash: &BlockHash, number: u64) -> Result<(), super::PinError> {
		if self.is_pruned(hash, number) != IsPruned::NotPruned {
			return Err(super::PinError::InvalidBlock);
		}
		*self.pinned.entry(hash.clone()).or_default() += 1;
		Ok(())
	}

	pub fn unpin(&mut self, hash: &BlockHash) {
		if let Some(count) = self.pinned.get_mut(hash) {
			*count -= 1;
			if *count == 0 {
				self.pinned.remove(hash);
			}
		}
	}

	pub fn reset<D: MetaDb>(
		&mut self,
		db: &D,
		nomt: &Nomt<Blake3Hasher>,
	) -> Result<(), Error<D::Error>> {
		let mut restored = Self::new(self.mode.clone(), db, nomt)?;
		restored.pinned = std::mem::take(&mut self.pinned);
		restored.canonicalization_lock = self.canonicalization_lock.clone();
		*self = restored;
		Ok(())
	}

	pub fn revert_one(&mut self) -> Option<CommitSet<Key>> {
		if !self.pinned.is_empty() {
			return None;
		}
		let level = self.levels.back()?;
		if level.blocks.iter().any(|b| self.pinned.contains_key(&b.hash)) {
			return None;
		}
		let mut commit = CommitSet::default();
		for block in self.levels.pop_back()?.blocks {
			self.parents.remove(&block.hash);
			commit.meta.deleted.push(block.journal_key);
		}
		Some(commit)
	}

	pub fn remove(&mut self, hash: &BlockHash) -> Option<CommitSet<Key>> {
		// Only leaves can be removed individually. Removing an ancestor would break
		// the ancestry of another live overlay or a pinned state.
		if !self.pinned.is_empty() || self.parents.values().any(|p| p == hash) {
			return None;
		}
		let mut commit = CommitSet::default();
		for level in self.levels.iter_mut() {
			if let Some(index) = level.blocks.iter().position(|b| &b.hash == hash) {
				commit.meta.deleted.push(level.remove(index).journal_key);
				self.parents.remove(hash);
				while self.levels.back().map_or(false, |l| l.blocks.is_empty()) {
					self.levels.pop_back();
				}
				return Some(commit);
			}
		}
		None
	}

	pub fn overlays(&self, hash: &BlockHash) -> Result<Vec<Arc<NomtOverlay>>, StateDbError> {
		let mut overlays = vec![];

		if self.last_canonicalized.as_ref().map_or(false, |(h, _)| h == hash) {
			return Ok(overlays);
		}

		let mut next_hash = hash;
		for level in self.levels.iter().rev() {
			let Some(idx) = level.blocks.iter().position(|overlay| &overlay.hash == next_hash)
			else {
				// The overlay chain cannot be interrupted.
				if !overlays.is_empty() {
					return Err(StateDbError::InvalidBlock);
				}
				continue;
			};

			overlays.push(level.blocks[idx].overlay.clone());

			let Some(parent_hash) = self.parents.get(next_hash) else {
				return Err(StateDbError::InvalidBlock);
			};
			next_hash = parent_hash;
		}

		// The overlay chain can be empty only if the block that we are looking
		// for is the last finalized one, but that has been already checked.
		if overlays.is_empty() {
			return Err(StateDbError::InvalidBlock);
		}
		if self.last_canonicalized.as_ref().map_or(false, |(h, _)| h != next_hash) {
			return Err(StateDbError::InvalidParent);
		}

		Ok(overlays)
	}
}
