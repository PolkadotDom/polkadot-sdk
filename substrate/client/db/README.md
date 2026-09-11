Client backend that is backed by a database.

The state access benchmark has a separate package so database unit tests do not
build its kitchensink runtime fixture. Run it with
`cargo bench -p sc-client-db-benchmarks --bench state_access`.

# Canonicality vs. Finality

Finality indicates that a block will not be reverted, according to the consensus algorithm,
while canonicality indicates that the block may be reverted, but we will be unable to do so,
having discarded heavy state that will allow a chain reorganization.

Finality implies canonicality but not vice-versa.

License: GPL-3.0-or-later WITH Classpath-exception-2.0
