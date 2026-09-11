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
use crate::{
	columns,
	utils::{DatabaseType, NUM_COLUMNS},
};
/// A `Database` adapter for parity-db.
use sp_database::{error::DatabaseError, Change, ColumnId, Database, Transaction};

struct DbAdapter(parity_db::Db, Option<parking_lot::Mutex<()>>, std::sync::atomic::AtomicBool);

fn handle_err<T>(result: parity_db::Result<T>) -> T {
	match result {
		Ok(r) => r,
		Err(e) => {
			panic!("Critical database error: {:?}", e);
		},
	}
}

/// Wrap parity-db database into a trait object that implements `sp_database::Database`
pub fn open<H: Clone + AsRef<[u8]>>(
	path: &std::path::Path,
	db_type: DatabaseType,
	create: bool,
	upgrade: bool,
) -> parity_db::Result<std::sync::Arc<dyn Database<H>>> {
	open_impl(path, db_type, create, upgrade, false)
}

/// NOMT redo intents require a durable metadata commit before touching the state store.
pub fn open_nomt<H: Clone + AsRef<[u8]>>(
	path: &std::path::Path,
	db_type: DatabaseType,
	create: bool,
) -> parity_db::Result<std::sync::Arc<dyn Database<H>>> {
	open_impl(path, db_type, create, false, true)
}

fn open_impl<H: Clone + AsRef<[u8]>>(
	path: &std::path::Path,
	db_type: DatabaseType,
	create: bool,
	upgrade: bool,
	durable: bool,
) -> parity_db::Result<std::sync::Arc<dyn Database<H>>> {
	let mut config = parity_db::Options::with_columns(path, NUM_COLUMNS as u8);
	if durable {
		config.with_background_thread = false;
		config.sync_wal = true;
		config.sync_data = true;
	}

	match db_type {
		DatabaseType::Full => {
			let compressed = [
				columns::STATE,
				columns::HEADER,
				columns::BODY,
				columns::BODY_INDEX,
				columns::TRANSACTION,
				columns::JUSTIFICATIONS,
			];

			for i in compressed {
				let column = &mut config.columns[i as usize];
				column.compression = parity_db::CompressionType::Lz4;
			}

			let state_col = &mut config.columns[columns::STATE as usize];
			state_col.ref_counted = true;
			state_col.preimage = true;
			state_col.uniform = true;

			let tx_col = &mut config.columns[columns::TRANSACTION as usize];
			tx_col.ref_counted = true;
			tx_col.preimage = true;
			tx_col.uniform = true;
		},
	}

	if upgrade {
		log::info!("Upgrading database metadata.");
		if let Some(meta) = parity_db::Options::load_metadata(path)? {
			config.write_metadata_with_version(path, &meta.salt, Some(meta.version))?;
		}
	}

	let db = if create {
		parity_db::Db::open_or_create(&config)?
	} else {
		parity_db::Db::open(&config)?
	};

	Ok(std::sync::Arc::new(DbAdapter(
		db,
		durable.then(|| parking_lot::Mutex::new(())),
		std::sync::atomic::AtomicBool::new(false),
	)))
}

fn ref_counted_column(col: u32) -> bool {
	col == columns::TRANSACTION || col == columns::STATE
}

impl<H: Clone + AsRef<[u8]>> Database<H> for DbAdapter {
	fn commit(&self, transaction: Transaction<H>) -> Result<(), DatabaseError> {
		let _commit_guard = self.1.as_ref().map(|lock| lock.lock());
		if self.2.load(std::sync::atomic::Ordering::Acquire) {
			return Err(DatabaseError(Box::new(parity_db::Error::InvalidInput(
				"Database commit failed previously; restart is required".into(),
			))));
		}
		// Reject invalid operations before ParityDB can enqueue any part of the batch.
		for change in &transaction.kvdb_changes {
			if let Change::Store(col, ..) | Change::Reference(col, ..) | Change::Release(col, ..) =
				change
			{
				if !ref_counted_column(*col) {
					return Err(DatabaseError(Box::new(parity_db::Error::InvalidInput(format!(
						"Ref counted operation on non ref counted column {col}"
					)))));
				}
			}
		}
		let result = (|| {
			self.0
				.commit_changes(transaction.kvdb_changes.into_iter().map(|change| match change {
					Change::Set(col, key, value) => {
						(col as u8, parity_db::Operation::Set(key, value))
					},
					Change::Remove(col, key) => (col as u8, parity_db::Operation::Dereference(key)),
					Change::Store(col, key, value) => {
						(col as u8, parity_db::Operation::Set(key.as_ref().to_vec(), value))
					},
					Change::Reference(col, key) => {
						(col as u8, parity_db::Operation::Reference(key.as_ref().to_vec()))
					},
					Change::Release(col, key) => {
						(col as u8, parity_db::Operation::Dereference(key.as_ref().to_vec()))
					},
				}))
				.map_err(|e| DatabaseError(Box::new(e)))?;
			if self.1.is_some() {
				// Workers are disabled for this adapter, so no commit can be between the
				// queue and the WAL while we flush. Return only after the WAL is fsynced.
				self.0.process_commits().map_err(|e| DatabaseError(Box::new(e)))?;
				self.0.flush_logs().map_err(|e| DatabaseError(Box::new(e)))?;
				self.0.enact_logs().map_err(|e| DatabaseError(Box::new(e)))?;
				self.0.clean_logs().map_err(|e| DatabaseError(Box::new(e)))?;
				// Service index growth as well, since there is no maintenance worker.
				self.0.process_reindex().map_err(|e| DatabaseError(Box::new(e)))?;
				self.0.flush_logs().map_err(|e| DatabaseError(Box::new(e)))?;
				self.0.enact_logs().map_err(|e| DatabaseError(Box::new(e)))?;
				self.0.clean_logs().map_err(|e| DatabaseError(Box::new(e)))?;
			}
			Ok(())
		})();
		if result.is_err() {
			self.2.store(true, std::sync::atomic::Ordering::Release);
		}
		result
	}

	fn get(&self, col: ColumnId, key: &[u8]) -> Option<Vec<u8>> {
		assert!(
			!self.2.load(std::sync::atomic::Ordering::Acquire),
			"Database is poisoned; restart required"
		);
		handle_err(self.0.get(col as u8, key))
	}

	fn contains(&self, col: ColumnId, key: &[u8]) -> bool {
		assert!(
			!self.2.load(std::sync::atomic::Ordering::Acquire),
			"Database is poisoned; restart required"
		);
		handle_err(self.0.get_size(col as u8, key)).is_some()
	}

	fn value_size(&self, col: ColumnId, key: &[u8]) -> Option<usize> {
		assert!(
			!self.2.load(std::sync::atomic::Ordering::Acquire),
			"Database is poisoned; restart required"
		);
		handle_err(self.0.get_size(col as u8, key)).map(|s| s as usize)
	}

	fn supports_ref_counting(&self) -> bool {
		true
	}

	fn sanitize_key(&self, key: &mut Vec<u8>) {
		let _prefix = key.drain(0..key.len() - crate::DB_HASH_LEN);
	}
}
