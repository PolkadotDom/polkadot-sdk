use polkadot_sdk::*;
use std::path::PathBuf;

/// Sub-commands supported by the collator.
#[allow(clippy::large_enum_variant)]
#[derive(Debug, clap::Subcommand)]
pub enum Subcommand {
	/// Manage the collator's Aura and networking keys.
	#[command(subcommand)]
	Key(sc_cli::KeySubcommand),

	/// Export the chain specification.
	#[command(alias = "build-spec")]
	ExportChainSpec {
		/// Chain spec and output options.
		#[command(flatten)]
		cmd: sc_cli::ExportChainSpecCmd,
		/// Accepted for Zombienet 1.x. The SDK exporter never adds a default bootnode.
		#[arg(long = "disable-default-bootnode", hide = true)]
		_disable_default_bootnode: bool,
	},

	/// Validate blocks.
	CheckBlock(sc_cli::CheckBlockCmd),

	/// Export blocks.
	ExportBlocks(sc_cli::ExportBlocksCmd),

	/// Export the state of a given block into a chain spec.
	ExportState(sc_cli::ExportStateCmd),

	/// Import blocks.
	ImportBlocks(sc_cli::ImportBlocksCmd),

	/// Revert the chain to a previous state.
	Revert(sc_cli::RevertCmd),

	/// Remove the whole chain.
	PurgeChain(cumulus_client_cli::PurgeChainCmd),

	/// Export the genesis head data of the parachain.
	///
	/// Head data is the encoded block header.
	#[command(alias = "export-genesis-state")]
	ExportGenesisHead(cumulus_client_cli::ExportGenesisHeadCommand),

	/// Export the genesis wasm of the parachain.
	ExportGenesisWasm(cumulus_client_cli::ExportGenesisWasmCommand),

	/// Sub-commands concerned with benchmarking.
	/// The pallet benchmarking moved to the `pallet` sub-command.
	#[command(subcommand)]
	Benchmark(frame_benchmarking_cli::BenchmarkCmd),
}

const AFTER_HELP_EXAMPLE: &str = color_print::cstr!(
	r#"<bold><underline>Examples:</></>
   <bold>parachain-template-node export-chain-spec --chain local --output local.json</>
           Export a local development chain spec with publicly known keys.
   <bold>parachain-template-node key insert --chain para.json --base-path data \
       --key-type aura --scheme Sr25519</>
           Insert an Aura key interactively before starting a collator.
   <bold>parachain-template-node --chain para.json --base-path data --database nomt \
       --sync full --blocks-pruning archive --state-pruning 256 --rpc-methods safe \
       -- --chain relay.json --database paritydb</>
           Run a follower with matching parachain and relay specifications.
           Add --collator before the separator to author blocks with an authorized Aura key.
 "#
);
#[derive(Debug, clap::Parser)]
#[command(
	propagate_version = true,
	args_conflicts_with_subcommands = true,
	subcommand_negates_reqs = true
)]
#[clap(after_help = AFTER_HELP_EXAMPLE)]
pub struct Cli {
	#[command(subcommand)]
	pub subcommand: Option<Subcommand>,

	#[command(flatten)]
	pub run: cumulus_client_cli::RunCmd,

	/// Disable automatic hardware benchmarks.
	///
	/// By default these benchmarks are automatically ran at startup and measure
	/// the CPU speed, the memory bandwidth and the disk speed.
	///
	/// The results are then printed out in the logs, and also sent as part of
	/// telemetry, if telemetry is enabled.
	#[arg(long)]
	pub no_hardware_benchmarks: bool,

	/// Relay chain arguments
	#[arg(raw = true)]
	pub relay_chain_args: Vec<String>,
}

#[derive(Debug)]
pub struct RelayChainCli {
	/// The actual relay chain cli object.
	pub base: polkadot_cli::RunCmd,

	/// Optional chain id that should be passed to the relay chain.
	pub chain_id: Option<String>,

	/// The base path that should be used by the relay chain.
	pub base_path: Option<PathBuf>,
}

impl RelayChainCli {
	/// Parse the relay chain CLI parameters using the para chain `Configuration`.
	pub fn new<'a>(
		para_config: &sc_service::Configuration,
		relay_chain_args: impl Iterator<Item = &'a String>,
	) -> Self {
		let extension = crate::chain_spec::Extensions::try_get(&*para_config.chain_spec);
		let chain_id = extension.map(|e| e.relay_chain.clone());
		let base_path = para_config.base_path.path().join("polkadot");
		Self {
			base_path: Some(base_path),
			chain_id,
			base: clap::Parser::parse_from(relay_chain_args),
		}
	}
}

#[cfg(test)]
mod tests {
	use super::{Cli, Subcommand};
	use clap::Parser;
	use polkadot_sdk::sc_cli::{self, CliConfiguration, Database, KeySubcommand, SyncMode};

	#[test]
	fn accepts_current_and_zombienet_chain_spec_exports() {
		for args in [
			vec!["node", "build-spec", "--chain", "local", "--disable-default-bootnode", "--raw"],
			vec!["node", "export-chain-spec", "--chain=local", "--raw"],
		] {
			let cli = Cli::try_parse_from(args).expect("valid chain spec command; qed");
			let Some(Subcommand::ExportChainSpec { cmd, .. }) = cli.subcommand else {
				panic!("expected chain spec export");
			};
			assert_eq!(cmd.chain, "local");
			assert!(cmd.raw);
		}
	}

	#[test]
	fn accepts_interactive_aura_insert() {
		let cli = Cli::try_parse_from([
			"node",
			"key",
			"insert",
			"--chain=para.json",
			"--base-path=data",
			"--key-type=aura",
			"--scheme=Sr25519",
		])
		.expect("valid key command; qed");
		assert!(matches!(cli.subcommand, Some(Subcommand::Key(KeySubcommand::Insert(_)))));
	}

	#[test]
	fn keeps_relay_database_separate_from_collator() -> sc_cli::Result<()> {
		let cli = Cli::try_parse_from([
			"node",
			"--collator",
			"--chain=para.json",
			"--database=nomt",
			"--sync=full",
			"--blocks-pruning=archive",
			"--state-pruning=256",
			"--rpc-methods=safe",
			"--",
			"--chain=relay.json",
			"--database=paritydb",
		])
		.expect("valid collator command; qed");
		let run = cli.run.normalize();
		assert!(run.role(false)?.is_authority());
		assert_eq!(run.database()?, Some(Database::Nomt));
		assert_eq!(run.network_params().map(|p| p.sync), Some(SyncMode::Full));
		assert_eq!(cli.relay_chain_args, ["--chain=relay.json", "--database=paritydb"]);
		Ok(())
	}
}
