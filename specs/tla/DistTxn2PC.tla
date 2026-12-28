----------------------------- MODULE DistTxn2PC -----------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Shards,         \* Set of participating shard IDs (e.g., {"s1", "s2"})
    Keys            \* Set of logical keys across shards

VARIABLES
    txnStatus,      \* "PENDING" | "STAGING" | "COMMITTED" | "ABORTED"
    intents,        \* intents[s] : "none" | "written" | "committed" | "aborted"
    hlcTs,          \* HLC timestamp assigned to transaction
    coordAlive,     \* TRUE if coordinator is alive
    readerSaw       \* Set of observed values ("none" | "committed" | "dirty")

vars == <<txnStatus, intents, hlcTs, coordAlive, readerSaw>>

Init ==
    /\ txnStatus = "PENDING"
    /\ intents = [s \in Shards |-> "none"]
    /\ hlcTs = 1
    /\ coordAlive = TRUE
    /\ readerSaw = {}

BeginStaging ==
    /\ txnStatus = "PENDING"
    /\ coordAlive
    /\ txnStatus' = "STAGING"
    /\ hlcTs' = hlcTs + 1
    /\ UNCHANGED <<intents, coordAlive, readerSaw>>

WriteIntent(s) ==
    /\ txnStatus = "STAGING"
    /\ coordAlive
    /\ intents[s] = "none"
    /\ intents' = [intents EXCEPT ![s] = "written"]
    /\ UNCHANGED <<txnStatus, hlcTs, coordAlive, readerSaw>>

\* Parallel Commit: transitions STAGING -> COMMITTED once all intents are durable.
ParallelCommit ==
    /\ txnStatus = "STAGING"
    /\ \A s \in Shards : intents[s] = "written"
    /\ txnStatus' = "COMMITTED"
    /\ intents' = [s \in Shards |-> "committed"]
    /\ UNCHANGED <<hlcTs, coordAlive, readerSaw>>

AbortTxn ==
    /\ txnStatus \in {"PENDING", "STAGING"}
    /\ txnStatus' = "ABORTED"
    /\ intents' = [s \in Shards |-> IF intents[s] = "written" THEN "aborted" ELSE intents[s]]
    /\ UNCHANGED <<hlcTs, coordAlive, readerSaw>>

CoordCrash ==
    /\ coordAlive
    /\ coordAlive' = FALSE
    /\ UNCHANGED <<txnStatus, intents, hlcTs, readerSaw>>

\* Recovery inspects durable TxnRecord + shard intents: commits iff all intents written.
CoordRecover ==
    /\ ~coordAlive
    /\ coordAlive' = TRUE
    /\ IF txnStatus = "STAGING" /\ \A s \in Shards : intents[s] = "written"
       THEN /\ txnStatus' = "COMMITTED"
            /\ intents' = [s \in Shards |-> "committed"]
       ELSE IF txnStatus \in {"PENDING", "STAGING"}
            THEN /\ txnStatus' = "ABORTED"
                 /\ intents' = [s \in Shards |-> IF intents[s] = "written" THEN "aborted" ELSE intents[s]]
            ELSE UNCHANGED <<txnStatus, intents>>
    /\ UNCHANGED <<hlcTs, readerSaw>>

ReaderObserve(s) ==
    /\ LET v == IF intents[s] = "committed" THEN "committed" ELSE "none"
       IN readerSaw' = readerSaw \union {v}
    /\ UNCHANGED <<txnStatus, intents, hlcTs, coordAlive>>

Next ==
    \/ BeginStaging
    \/ \E s \in Shards : WriteIntent(s)
    \/ ParallelCommit
    \/ AbortTxn
    \/ CoordCrash
    \/ CoordRecover
    \/ \E s \in Shards : ReaderObserve(s)

Spec == Init /\ [][Next]_vars

\* ---- Safety Invariants ----

Atomicity ==
    (txnStatus = "COMMITTED" => \A s \in Shards : intents[s] = "committed")
    /\ (txnStatus = "ABORTED" => \A s \in Shards : intents[s] \in {"none", "aborted"})

CommitIrreversibility ==
    txnStatus = "COMMITTED" => \A s \in Shards : intents[s] # "aborted"

ParallelCommitEquivalence ==
    txnStatus = "COMMITTED" => \A s \in Shards : intents[s] = "committed"

NoDirtyRead ==
    "dirty" \notin readerSaw

=============================================================================
