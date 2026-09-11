//! Focused adversarial tests compile the exact validation backend used by the PVF.
extern crate alloc;

#[path = "../../../cumulus/pallets/parachain-system/src/validate_block/nomt_backend.rs"]
mod nomt_backend;
