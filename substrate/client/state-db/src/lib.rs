// This file is part of Substrate.

// Copyright (C) Parity Technologies (UK) Ltd.
// SPDX-License-Identifier: GPL-3.0-or-later WITH Classpath-exception-2.0

// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.

// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
// GNU General Public License for more details.

// You should have received a copy of the GNU General Public License
// along with this program. If not, see <https://www.gnu.org/licenses/>.

//! State database maintenance. Handles canonicalization and pruning in the database.
//!
//! # Canonicalization.
//! Canonicalization window tracks a tree of blocks identified by header hash. The in-memory
//! overlay allows to get any trie node that was inserted in any of the blocks within the window.
//! The overlay is journaled to the backing database and rebuilt on startup.
//! There's a limit of 32 blocks that may have the same block number in the canonicalization window.
//!
//! Canonicalization function selects one root from the top of the tree and discards all other roots
//! and their subtrees. Upon canonicalization all trie nodes that were inserted in the block are
//! added to the backing DB and block tracking is moved to the pruning window, where no forks are
//! allowed.
//!
//! # Canonicalization vs Finality
//! Database engine uses a notion of canonicality, rather then finality. A canonical block may not
//! be yet finalized from the perspective of the consensus engine, but it still can't be reverted in
//! the database. Most of the time during normal operation last canonical block is the same as last
//! finalized. However if finality stall for a long duration for some reason, there's only a certain
//! number of blocks that can fit in the non-canonical overlay, so canonicalization of an
//! unfinalized block may be forced.
//!
//! # Pruning.
//! See `RefWindow` for pruning algorithm details. `StateDb` prunes on each canonicalization until
//! pruning constraints are satisfied.

mod nomt_state_db;
mod noncanonical;
mod pruning;
#[cfg(test)]
mod test;
mod trie_state_db;

use codec::Codec;
use log::trace;
use noncanonical::NonCanonicalOverlay;
use parking_lot::RwLock;
use pruning::{HaveBlock, RefWindow};
use std::{
	collections::{hash_map::Entry, HashMap},
	fmt,
};

use nomt::Overlay as NomtOverlay;
use trie_state_db::to_meta_key;
pub use trie_state_db::{ChangeSet, CommitSet, MetaDb, NodeDb};

const LOG_TARGET: &str = "state-db";
const LOG_TARGET_PIN: &str = "state-db::pin";
const PRUNING_MODE: &[u8] = b"mode";
const PRUNING_MODE_ARCHIVE: &[u8] = b"archive";
const PRUNING_MODE_ARCHIVE_CANON: &[u8] = b"archive_canonical";
const PRUNING_MODE_CONSTRAINED: &[u8] = b"constrained";
pub(crate) const DEFAULT_MAX_BLOCK_CONSTRAINT: u32 = 256;

/// Database value type.
pub type DBValue = Vec<u8>;

/// Basic set of requirements for the Block hash and node key types.
pub trait Hash:
	Send
	+ Sync
	+ Sized
	+ Eq
	+ PartialEq
	+ Clone
	+ Default
	+ fmt::Debug
	+ Codec
	+ std::hash::Hash
	+ 'static
{
}
impl<
		T: Send
			+ Sync
			+ Sized
			+ Eq
			+ PartialEq
			+ Clone
			+ Default
			+ fmt::Debug
			+ Codec
			+ std::hash::Hash
			+ 'static,
	> Hash for T
{
}

/// Error type.
#[derive(Eq, PartialEq)]
pub enum Error<E> {
	/// Database backend error.
	Db(E),
	StateDb(StateDbError),
}

#[derive(Eq, PartialEq)]
pub enum StateDbError {
	/// `Codec` decoding error.
	Decoding(codec::Error),
	/// Trying to canonicalize invalid block.
	InvalidBlock,
	/// Trying to insert block with invalid number.
	InvalidBlockNumber,
	/// Trying to insert block with unknown parent.
	InvalidParent,
	/// Invalid pruning mode specified. Contains expected mode.
	IncompatiblePruningModes { stored: PruningMode, requested: PruningMode },
	/// Too many unfinalized sibling blocks inserted.
	TooManySiblingBlocks { number: u64 },
	/// Trying to insert existing block.
	BlockAlreadyExists,
	/// Invalid metadata
	Metadata(String),
	/// Trying to get a block record from db while it is not commit to db yet
	BlockUnavailable,
	/// Block record is missing from the pruning window
	BlockMissing,
}

impl<E> From<StateDbError> for Error<E> {
	fn from(inner: StateDbError) -> Self {
		Self::StateDb(inner)
	}
}

/// Pinning error type.
#[derive(Debug)]
pub enum PinError {
	/// Trying to pin invalid block.
	InvalidBlock,
}

impl<E: fmt::Debug> From<codec::Error> for Error<E> {
	fn from(x: codec::Error) -> Self {
		StateDbError::Decoding(x).into()
	}
}

impl<E: fmt::Debug> fmt::Debug for Error<E> {
	fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
		match self {
			Self::Db(e) => e.fmt(f),
			Self::StateDb(e) => e.fmt(f),
		}
	}
}

impl fmt::Debug for StateDbError {
	fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
		match self {
			Self::Decoding(e) => write!(f, "Error decoding sliceable value: {}", e),
			Self::InvalidBlock => write!(f, "Trying to canonicalize invalid block"),
			Self::InvalidBlockNumber => write!(f, "Trying to insert block with invalid number"),
			Self::InvalidParent => write!(f, "Trying to insert block with unknown parent"),
			Self::IncompatiblePruningModes { stored, requested } => write!(
				f,
				"Incompatible pruning modes [stored: {:?}; requested: {:?}]",
				stored, requested
			),
			Self::TooManySiblingBlocks { number } => {
				write!(f, "Too many sibling blocks at #{number} inserted")
			},
			Self::BlockAlreadyExists => write!(f, "Block already exists"),
			Self::Metadata(message) => write!(f, "Invalid metadata: {}", message),
			Self::BlockUnavailable => {
				write!(f, "Trying to get a block record from db while it is not commit to db yet")
			},
			Self::BlockMissing => write!(f, "Block record is missing from the pruning window"),
		}
	}
}

/// Pruning constraints. If none are specified pruning is
#[derive(Debug, Clone, Eq, PartialEq)]
pub struct Constraints {
	/// Maximum blocks. Defaults to 0 when unspecified, effectively keeping only non-canonical
	/// states.
	pub max_blocks: Option<u32>,
}

/// Pruning mode.
#[derive(Debug, Clone, Eq, PartialEq)]
pub enum PruningMode {
	/// Maintain a pruning window.
	Constrained(Constraints),
	/// No pruning. Canonicalization is a no-op.
	ArchiveAll,
	/// Canonicalization discards non-canonical nodes. All the canonical nodes are kept in the DB.
	ArchiveCanonical,
}

impl PruningMode {
	/// Create a mode that keeps given number of blocks.
	pub fn blocks_pruning(n: u32) -> PruningMode {
		PruningMode::Constrained(Constraints { max_blocks: Some(n) })
	}

	/// Is this an archive (either ArchiveAll or ArchiveCanonical) pruning mode?
	pub fn is_archive(&self) -> bool {
		match *self {
			PruningMode::ArchiveAll | PruningMode::ArchiveCanonical => true,
			PruningMode::Constrained(_) => false,
		}
	}

	/// Returns the pruning mode
	pub fn id(&self) -> &[u8] {
		match self {
			PruningMode::ArchiveAll => PRUNING_MODE_ARCHIVE,
			PruningMode::ArchiveCanonical => PRUNING_MODE_ARCHIVE_CANON,
			PruningMode::Constrained(_) => PRUNING_MODE_CONSTRAINED,
		}
	}

	pub fn from_id(id: &[u8]) -> Option<Self> {
		match id {
			PRUNING_MODE_ARCHIVE => Some(Self::ArchiveAll),
			PRUNING_MODE_ARCHIVE_CANON => Some(Self::ArchiveCanonical),
			PRUNING_MODE_CONSTRAINED => Some(Self::Constrained(Default::default())),
			_ => None,
		}
	}
}

impl Default for PruningMode {
	fn default() -> Self {
		PruningMode::Constrained(Default::default())
	}
}

impl Default for Constraints {
	fn default() -> Self {
		Self { max_blocks: Some(DEFAULT_MAX_BLOCK_CONSTRAINT) }
	}
}

/// Status information about the last canonicalized block.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum LastCanonicalized {
	/// Not yet have canonicalized any block.
	None,
	/// The given block number is the last canonicalized block.
	Block(u64),
	/// No canonicalization is happening (pruning mode is archive all).
	NotCanonicalizing,
}

pub enum Changes<Key: Hash> {
	Kvdb(ChangeSet<Key>),
	Nomt(NomtOverlay),
}

pub enum CommitChanges<Key: Hash> {
	Kvdb(CommitSet<Key>),
	Nomt { nomt_changes: sp_database::NomtChanges, db_changes: CommitSet<Key> },
}

impl<Key: Hash> Changes<Key> {
	pub fn trie_changes(self) -> ChangeSet<Key> {
		match self {
			Changes::Kvdb(commit_set) => commit_set,
			_ => unreachable!(),
		}
	}

	pub fn nomt_changes(self) -> NomtOverlay {
		match self {
			Changes::Nomt(overlay) => overlay,
			_ => unreachable!(),
		}
	}
}

enum InnerStateDb<BlockHash: Hash, Key: Hash, D: MetaDb> {
	Trie(trie_state_db::StateDb<BlockHash, Key, D>),
	Nomt(nomt_state_db::StateDb<BlockHash, Key>),
}

/// State DB maintenance. See module description.
/// Can be shared across threads.
pub struct StateDb<BlockHash: Hash, Key: Hash, D: trie_state_db::MetaDb> {
	nomt: bool,
	db: RwLock<InnerStateDb<BlockHash, Key, D>>,
}

impl<BlockHash: Hash, Key: Hash, D: MetaDb> StateDb<BlockHash, Key, D> {
	/// Create an instance of [`StateDb`].
	pub fn open_trie_state_db(
		db: D,
		requested_mode: Option<PruningMode>,
		ref_counting: bool,
		should_init: bool,
	) -> Result<(CommitSet<Key>, StateDb<BlockHash, Key, D>), Error<D::Error>> {
		let stored_mode = fetch_stored_pruning_mode(&db)?;

		let selected_mode = match (should_init, stored_mode, requested_mode) {
			(true, stored_mode, requested_mode) => {
				assert!(stored_mode.is_none(), "The storage has just been initialized. No meta-data is expected to be found in it.");
				requested_mode.unwrap_or_default()
			},

			(false, None, _) => {
				return Err(StateDbError::Metadata(
					"An existing StateDb does not have PRUNING_MODE stored in its meta-data".into(),
				)
				.into())
			},

			(false, Some(stored), None) => stored,

			(false, Some(stored), Some(requested)) => choose_pruning_mode(stored, requested)?,
		};

		let db_init_commit_set = if should_init {
			let mut cs: CommitSet<Key> = Default::default();

			let key = to_meta_key(PRUNING_MODE, &());
			let value = selected_mode.id().to_owned();

			cs.meta.inserted.push((key, value));

			cs
		} else {
			Default::default()
		};

		let state_db = StateDb {
			nomt: false,
			db: RwLock::new(InnerStateDb::Trie(trie_state_db::StateDb::new(
				selected_mode,
				ref_counting,
				db,
			)?)),
		};

		Ok((db_init_commit_set, state_db))
	}

	pub fn open_nomt_state_db(
		requested_mode: Option<PruningMode>,
		meta_db: &D,
		nomt: std::sync::Arc<nomt::Nomt<nomt::hasher::Blake3Hasher>>,
	) -> Result<StateDb<BlockHash, Key, D>, Error<D::Error>> {
		let pruning_mode = match requested_mode.unwrap_or_default() {
			PruningMode::ArchiveAll | PruningMode::ArchiveCanonical => {
				return Err(StateDbError::Metadata(
					"NOMT requires constrained state pruning".into(),
				)
				.into())
			},
			pruning_mode => pruning_mode,
		};

		Ok(StateDb {
			nomt: true,
			db: RwLock::new(InnerStateDb::Nomt(nomt_state_db::StateDb::new(
				pruning_mode,
				meta_db,
				&nomt,
			)?)),
		})
	}

	pub fn pruning_mode(&self) -> PruningMode {
		match *self.db.read() {
			InnerStateDb::Trie(ref trie_state_db) => trie_state_db.mode.clone(),
			InnerStateDb::Nomt(ref nomt_state_db) => nomt_state_db.mode.clone(),
		}
	}

	/// Add a new non-canonical block.
	// TODO: the option could be removed now.
	pub fn insert_block(
		&self,
		hash: &BlockHash,
		number: u64,
		parent_hash: &BlockHash,
		changes: Changes<Key>,
	) -> Result<CommitSet<Key>, Error<D::Error>> {
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => {
				let commit_set = trie_state_db.insert_block(
					hash,
					number,
					parent_hash,
					changes.trie_changes(),
				)?;
				Ok(commit_set)
			},
			InnerStateDb::Nomt(ref mut nomt_state_db) => {
				let commit = nomt_state_db.insert_block(
					hash,
					number,
					parent_hash,
					changes.nomt_changes(),
				)?;
				Ok(commit)
			},
		}
	}

	/// Finalize a previously inserted block.
	pub fn canonicalize_block(
		&self,
		hash: &BlockHash,
	) -> Result<CommitChanges<Key>, Error<D::Error>> {
		let guard = self.canonicalization_guard();
		self.canonicalize_block_with_guard(hash, guard)
	}

	/// Canonicalize with an already acquired snapshot guard. The client also
	/// obtains exclusive access to NOMT before calling this method.
	pub fn canonicalize_block_with_guard(
		&self,
		hash: &BlockHash,
		guard: Option<parking_lot::ArcMutexGuard<parking_lot::RawMutex, ()>>,
	) -> Result<CommitChanges<Key>, Error<D::Error>> {
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => {
				Ok(CommitChanges::Kvdb(trie_state_db.canonicalize_block(hash)?))
			},
			InnerStateDb::Nomt(ref mut nomt_state_db) => {
				let (nomt_changes, db_changes) = nomt_state_db
					.canonicalize_block(hash, guard.expect("NOMT has a canonicalization lock"))?;
				Ok(CommitChanges::Nomt { nomt_changes, db_changes })
			},
		}
	}

	/// Prevents pruning of specified block and its descendants.
	/// `hint` used for further checking if the given block exists
	pub fn pin<F>(&self, hash: &BlockHash, number: u64, hint: F) -> Result<(), PinError>
	where
		F: Fn() -> bool,
	{
		let _guard = self.canonicalization_guard();
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => trie_state_db.pin(hash, number, hint),
			InnerStateDb::Nomt(ref mut db) => db.pin(hash, number),
		}
	}

	/// Allows pruning of specified block.
	pub fn unpin(&self, hash: &BlockHash) {
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => trie_state_db.unpin(hash),
			InnerStateDb::Nomt(ref mut db) => db.unpin(hash),
		}
	}

	/// Confirm that all changes made to commit sets are on disk. Allows for temporarily pinned
	/// blocks to be released.
	pub fn sync(&self) {
		if self.nomt {
			return;
		}
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => trie_state_db.sync(),
			_ => unreachable!(),
		}
	}

	/// Get a value from non-canonical/pruning overlay or the backing DB.
	pub fn get<DB: NodeDb, Q: ?Sized>(
		&self,
		key: &Q,
		db: &DB,
	) -> Result<Option<DBValue>, Error<DB::Error>>
	where
		Q: AsRef<DB::Key>,
		Key: std::borrow::Borrow<Q>,
		Q: std::hash::Hash + Eq,
	{
		if self.nomt {
			return Err(
				StateDbError::Metadata("Trie-node reads are unavailable on NOMT".into()).into()
			);
		}
		match *self.db.read() {
			InnerStateDb::Trie(ref trie_state_db) => trie_state_db.get(key, db),
			_ => unreachable!(),
		}
	}

	/// Revert all non-canonical blocks with the best block number.
	/// Returns a database commit or `None` if not possible.
	/// For archive an empty commit set is returned.
	pub fn revert_one(&self) -> Option<CommitSet<Key>> {
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => trie_state_db.revert_one(),
			InnerStateDb::Nomt(ref mut db) => db.revert_one(),
		}
	}

	/// Remove specified non-canonical block.
	/// Returns a database commit or `None` if not possible.
	pub fn remove(&self, hash: &BlockHash) -> Option<CommitSet<Key>> {
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => trie_state_db.remove(hash),
			InnerStateDb::Nomt(ref mut db) => db.remove(hash),
		}
	}

	/// Returns last canonicalized block.
	pub fn last_canonicalized(&self) -> LastCanonicalized {
		match *self.db.read() {
			InnerStateDb::Trie(ref trie_state_db) => trie_state_db.last_canonicalized(),
			InnerStateDb::Nomt(ref nomt_state_db) => nomt_state_db.last_canonicalized(),
		}
	}

	/// Returns `true` until the first block is inserted or canonicalized.
	///
	/// State-db only knows the blocks that went through it. A state sync writes its trie nodes
	/// straight to the database, so they do not change the answer.
	///
	/// Always `false` in [`PruningMode::ArchiveAll`], where state-db does not track blocks.
	pub fn is_empty(&self) -> bool {
		match &*self.db.read() {
			InnerStateDb::Trie(db) => {
				db.mode != PruningMode::ArchiveAll && db.non_canonical.is_empty()
			},
			InnerStateDb::Nomt(db) => db.is_empty(),
		}
	}

	/// Check if block is pruned away.
	pub fn is_pruned(&self, hash: &BlockHash, number: u64) -> IsPruned {
		match *self.db.read() {
			InnerStateDb::Trie(ref trie_state_db) => trie_state_db.is_pruned(hash, number),
			InnerStateDb::Nomt(ref nomt_state_db) => nomt_state_db.is_pruned(hash, number),
		}
	}

	/// Reset in-memory changes to the last disk-backed state.
	pub fn reset(&self, db: D) -> Result<(), Error<D::Error>> {
		match *self.db.write() {
			InnerStateDb::Trie(ref mut trie_state_db) => {
				*trie_state_db = trie_state_db::StateDb::new(
					trie_state_db.mode.clone(),
					trie_state_db.ref_counting,
					db,
				)?;
			},
			InnerStateDb::Nomt(_) => {
				return Err(StateDbError::Metadata(
					"Use reset_nomt to reset an e-NOMT backend".into(),
				)
				.into())
			},
		};

		Ok(())
	}

	/// Rebuild uncommitted overlays from durable metadata after an import failure.
	pub fn reset_nomt(
		&self,
		db: &D,
		nomt: &nomt::Nomt<nomt::hasher::Blake3Hasher>,
	) -> Result<(), Error<D::Error>> {
		match *self.db.write() {
			InnerStateDb::Nomt(ref mut state) => state.reset(db, nomt),
			_ => Err(StateDbError::Metadata("Not a NOMT backend".into()).into()),
		}
	}

	pub fn overlays(
		&self,
		hash: &BlockHash,
	) -> Result<Vec<std::sync::Arc<NomtOverlay>>, Error<D::Error>> {
		match *self.db.read() {
			InnerStateDb::Nomt(ref nomt_state_db) => Ok(nomt_state_db.overlays(hash)?),
			_ => unimplemented!(),
		}
	}

	pub fn wait_for_canonicalization(&self) {
		let _guard = self.canonicalization_guard();
	}

	/// Serialize a database/overlay snapshot with canonicalization. Never wait for
	/// this lock while holding the state-db lock or a NOMT database read guard.
	pub fn canonicalization_guard(
		&self,
	) -> Option<parking_lot::ArcMutexGuard<parking_lot::RawMutex, ()>> {
		let lock = match &*self.db.read() {
			InnerStateDb::Nomt(state) => Some(state.canonicalization_lock.clone()),
			_ => None,
		};
		lock.map(|lock| lock.lock_arc())
	}
}

/// The result return by `StateDb::is_pruned`
#[derive(Debug, PartialEq, Eq)]
pub enum IsPruned {
	/// Definitely pruned
	Pruned,
	/// Definitely not pruned
	NotPruned,
	/// May or may not pruned, need further checking
	MaybePruned,
}

fn fetch_stored_pruning_mode<D: MetaDb>(db: &D) -> Result<Option<PruningMode>, Error<D::Error>> {
	let meta_key_mode = to_meta_key(PRUNING_MODE, &());
	if let Some(stored_mode) = db.get_meta(&meta_key_mode).map_err(Error::Db)? {
		if let Some(mode) = PruningMode::from_id(&stored_mode) {
			Ok(Some(mode))
		} else {
			Err(StateDbError::Metadata(format!(
				"Invalid value stored for PRUNING_MODE: {:02x?}",
				stored_mode
			))
			.into())
		}
	} else {
		Ok(None)
	}
}

fn choose_pruning_mode(
	stored: PruningMode,
	requested: PruningMode,
) -> Result<PruningMode, StateDbError> {
	match (stored, requested) {
		(PruningMode::ArchiveAll, PruningMode::ArchiveAll) => Ok(PruningMode::ArchiveAll),
		(PruningMode::ArchiveCanonical, PruningMode::ArchiveCanonical) => {
			Ok(PruningMode::ArchiveCanonical)
		},
		(PruningMode::Constrained(_), PruningMode::Constrained(requested)) => {
			Ok(PruningMode::Constrained(requested))
		},
		(stored, requested) => Err(StateDbError::IncompatiblePruningModes { requested, stored }),
	}
}

#[cfg(test)]
mod tests {
	use crate::{
		test::{make_changeset, make_db, TestDb},
		Changes, CommitChanges, Constraints, Error, IsPruned, PruningMode, StateDb, StateDbError,
	};
	use sp_core::H256;

	fn commit_trie(db: &mut TestDb, changes: CommitChanges<H256>) {
		match changes {
			CommitChanges::Kvdb(commit) => db.commit(&commit),
			CommitChanges::Nomt { .. } => panic!("Trie test returned NOMT changes"),
		}
	}

	fn make_test_db(settings: PruningMode) -> (TestDb, StateDb<H256, H256, TestDb>) {
		let mut db = make_db(&[91, 921, 922, 93, 94]);
		let (state_db_init, state_db) =
			StateDb::open_trie_state_db(db.clone(), Some(settings), false, true).unwrap();
		db.commit(&state_db_init);

		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(1),
					1,
					&H256::from_low_u64_be(0),
					Changes::Kvdb(make_changeset(&[1], &[91])),
				)
				.unwrap(),
		);
		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(21),
					2,
					&H256::from_low_u64_be(1),
					Changes::Kvdb(make_changeset(&[21], &[921, 1])),
				)
				.unwrap(),
		);
		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(22),
					2,
					&H256::from_low_u64_be(1),
					Changes::Kvdb(make_changeset(&[22], &[922])),
				)
				.unwrap(),
		);
		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(3),
					3,
					&H256::from_low_u64_be(21),
					Changes::Kvdb(make_changeset(&[3], &[93])),
				)
				.unwrap(),
		);
		commit_trie(&mut db, state_db.canonicalize_block(&H256::from_low_u64_be(1)).unwrap());
		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(4),
					4,
					&H256::from_low_u64_be(3),
					Changes::Kvdb(make_changeset(&[4], &[94])),
				)
				.unwrap(),
		);
		commit_trie(&mut db, state_db.canonicalize_block(&H256::from_low_u64_be(21)).unwrap());
		commit_trie(&mut db, state_db.canonicalize_block(&H256::from_low_u64_be(3)).unwrap());

		(db, state_db)
	}

	#[test]
	fn full_archive_keeps_everything() {
		let (db, sdb) = make_test_db(PruningMode::ArchiveAll);
		assert!(db.data_eq(&make_db(&[1, 21, 22, 3, 4, 91, 921, 922, 93, 94])));
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(0), 0), IsPruned::NotPruned);
	}

	#[test]
	fn canonical_archive_keeps_canonical() {
		let (db, _) = make_test_db(PruningMode::ArchiveCanonical);
		assert!(db.data_eq(&make_db(&[1, 21, 3, 91, 921, 922, 93, 94])));
	}

	#[test]
	fn is_empty_until_the_first_block_except_in_archive_all() {
		let mut db = make_db(&[]);
		let (state_db_init, state_db) = StateDb::open_trie_state_db(
			db.clone(),
			Some(PruningMode::Constrained(Constraints { max_blocks: Some(1) })),
			false,
			true,
		)
		.unwrap();
		db.commit(&state_db_init);
		assert!(state_db.is_empty());

		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(1),
					1,
					&H256::from_low_u64_be(0),
					Changes::Kvdb(make_changeset(&[1], &[])),
				)
				.unwrap(),
		);
		assert!(!state_db.is_empty(), "a non-canonical block counts");

		// The journal survives a restart.
		let (_, reopened) = StateDb::<H256, H256, TestDb>::open_trie_state_db(
			db.clone(),
			Some(PruningMode::Constrained(Constraints { max_blocks: Some(1) })),
			false,
			false,
		)
		.unwrap();
		assert!(!reopened.is_empty());

		commit_trie(&mut db, state_db.canonicalize_block(&H256::from_low_u64_be(1)).unwrap());
		assert!(!state_db.is_empty(), "a canonical block counts");

		let mut db = make_db(&[]);
		let (state_db_init, state_db) = StateDb::<H256, H256, TestDb>::open_trie_state_db(
			db.clone(),
			Some(PruningMode::ArchiveAll),
			false,
			true,
		)
		.unwrap();
		db.commit(&state_db_init);
		assert!(!state_db.is_empty(), "archive-all never is");
	}

	#[test]
	fn block_record_unavailable() {
		let (mut db, state_db) =
			make_test_db(PruningMode::Constrained(Constraints { max_blocks: Some(1) }));
		// import 2 blocks
		for i in &[5, 6] {
			db.commit(
				&state_db
					.insert_block(
						&H256::from_low_u64_be(*i),
						*i,
						&H256::from_low_u64_be(*i - 1),
						Changes::Kvdb(make_changeset(&[], &[])),
					)
					.unwrap(),
			);
		}
		// canonicalize block 4 but not commit it to db
		let c1 = state_db.canonicalize_block(&H256::from_low_u64_be(4)).unwrap();
		assert_eq!(state_db.is_pruned(&H256::from_low_u64_be(3), 3), IsPruned::Pruned);

		// canonicalize block 5 but not commit it to db, block 4 is not pruned due to it is not
		// commit to db yet (unavailable), return `MaybePruned` here because `apply_pending` is not
		// called and block 3 is still in cache
		let c2 = state_db.canonicalize_block(&H256::from_low_u64_be(5)).unwrap();
		assert_eq!(state_db.is_pruned(&H256::from_low_u64_be(4), 4), IsPruned::MaybePruned);

		// commit block 4 and 5 to db, and import a new block will prune both block 4 and 5
		commit_trie(&mut db, c1);
		commit_trie(&mut db, c2);
		commit_trie(&mut db, state_db.canonicalize_block(&H256::from_low_u64_be(6)).unwrap());
		assert_eq!(state_db.is_pruned(&H256::from_low_u64_be(4), 4), IsPruned::Pruned);
		assert_eq!(state_db.is_pruned(&H256::from_low_u64_be(5), 5), IsPruned::Pruned);
	}

	#[test]
	fn prune_window_0() {
		let (db, _) = make_test_db(PruningMode::Constrained(Constraints { max_blocks: Some(0) }));
		assert!(db.data_eq(&make_db(&[21, 3, 922, 94])));
	}

	#[test]
	fn prune_window_1() {
		let (db, sdb) = make_test_db(PruningMode::Constrained(Constraints { max_blocks: Some(1) }));
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(0), 0), IsPruned::Pruned);
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(1), 1), IsPruned::Pruned);
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(21), 2), IsPruned::Pruned);
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(22), 2), IsPruned::Pruned);
		assert!(db.data_eq(&make_db(&[21, 3, 922, 93, 94])));
	}

	#[test]
	fn prune_window_2() {
		let (db, sdb) = make_test_db(PruningMode::Constrained(Constraints { max_blocks: Some(2) }));
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(0), 0), IsPruned::Pruned);
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(1), 1), IsPruned::Pruned);
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(21), 2), IsPruned::NotPruned);
		assert_eq!(sdb.is_pruned(&H256::from_low_u64_be(22), 2), IsPruned::Pruned);
		assert!(db.data_eq(&make_db(&[1, 21, 3, 921, 922, 93, 94])));
	}

	#[test]
	fn detects_incompatible_mode() {
		let mut db = make_db(&[]);
		let (state_db_init, state_db) =
			StateDb::open_trie_state_db(db.clone(), Some(PruningMode::ArchiveAll), false, true)
				.unwrap();
		db.commit(&state_db_init);
		db.commit(
			&state_db
				.insert_block(
					&H256::from_low_u64_be(0),
					0,
					&H256::from_low_u64_be(0),
					Changes::Kvdb(make_changeset(&[], &[])),
				)
				.unwrap(),
		);
		let new_mode = PruningMode::Constrained(Constraints { max_blocks: Some(2) });
		let state_db_open_result: Result<(_, StateDb<H256, H256, TestDb>), _> =
			StateDb::open_trie_state_db(db.clone(), Some(new_mode), false, false);
		assert!(state_db_open_result.is_err());
	}

	fn check_stored_and_requested_mode_compatibility(
		mode_when_created: Option<PruningMode>,
		mode_when_reopened: Option<PruningMode>,
		expected_effective_mode_when_reopened: Result<PruningMode, ()>,
	) {
		let mut db = make_db(&[]);
		let (state_db_init, state_db) = StateDb::<H256, H256, TestDb>::open_trie_state_db(
			db.clone(),
			mode_when_created,
			false,
			true,
		)
		.unwrap();
		db.commit(&state_db_init);
		std::mem::drop(state_db);

		let state_db_reopen_result = StateDb::<H256, H256, TestDb>::open_trie_state_db(
			db.clone(),
			mode_when_reopened,
			false,
			false,
		);
		if let Ok(expected_mode) = expected_effective_mode_when_reopened {
			let (state_db_init, state_db_reopened) = state_db_reopen_result.unwrap();
			db.commit(&state_db_init);
			assert_eq!(state_db_reopened.pruning_mode(), expected_mode,)
		} else {
			assert!(matches!(
				state_db_reopen_result,
				Err(Error::StateDb(StateDbError::IncompatiblePruningModes { .. }))
			));
		}
	}

	#[test]
	fn pruning_mode_compatibility() {
		for (created, reopened, expected) in [
			(None, None, Ok(PruningMode::blocks_pruning(256))),
			(None, Some(PruningMode::blocks_pruning(256)), Ok(PruningMode::blocks_pruning(256))),
			(None, Some(PruningMode::blocks_pruning(128)), Ok(PruningMode::blocks_pruning(128))),
			(None, Some(PruningMode::blocks_pruning(512)), Ok(PruningMode::blocks_pruning(512))),
			(None, Some(PruningMode::ArchiveAll), Err(())),
			(None, Some(PruningMode::ArchiveCanonical), Err(())),
			(Some(PruningMode::blocks_pruning(256)), None, Ok(PruningMode::blocks_pruning(256))),
			(
				Some(PruningMode::blocks_pruning(256)),
				Some(PruningMode::blocks_pruning(256)),
				Ok(PruningMode::blocks_pruning(256)),
			),
			(
				Some(PruningMode::blocks_pruning(256)),
				Some(PruningMode::blocks_pruning(128)),
				Ok(PruningMode::blocks_pruning(128)),
			),
			(
				Some(PruningMode::blocks_pruning(256)),
				Some(PruningMode::blocks_pruning(512)),
				Ok(PruningMode::blocks_pruning(512)),
			),
			(Some(PruningMode::blocks_pruning(256)), Some(PruningMode::ArchiveAll), Err(())),
			(Some(PruningMode::blocks_pruning(256)), Some(PruningMode::ArchiveCanonical), Err(())),
			(Some(PruningMode::ArchiveAll), None, Ok(PruningMode::ArchiveAll)),
			(Some(PruningMode::ArchiveAll), Some(PruningMode::blocks_pruning(256)), Err(())),
			(Some(PruningMode::ArchiveAll), Some(PruningMode::blocks_pruning(128)), Err(())),
			(Some(PruningMode::ArchiveAll), Some(PruningMode::blocks_pruning(512)), Err(())),
			(
				Some(PruningMode::ArchiveAll),
				Some(PruningMode::ArchiveAll),
				Ok(PruningMode::ArchiveAll),
			),
			(Some(PruningMode::ArchiveAll), Some(PruningMode::ArchiveCanonical), Err(())),
			(Some(PruningMode::ArchiveCanonical), None, Ok(PruningMode::ArchiveCanonical)),
			(Some(PruningMode::ArchiveCanonical), Some(PruningMode::blocks_pruning(256)), Err(())),
			(Some(PruningMode::ArchiveCanonical), Some(PruningMode::blocks_pruning(128)), Err(())),
			(Some(PruningMode::ArchiveCanonical), Some(PruningMode::blocks_pruning(512)), Err(())),
			(Some(PruningMode::ArchiveCanonical), Some(PruningMode::ArchiveAll), Err(())),
			(
				Some(PruningMode::ArchiveCanonical),
				Some(PruningMode::ArchiveCanonical),
				Ok(PruningMode::ArchiveCanonical),
			),
		] {
			check_stored_and_requested_mode_compatibility(created, reopened, expected);
		}
	}
}
