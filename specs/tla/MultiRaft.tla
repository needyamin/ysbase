----------------------------- MODULE MultiRaft -----------------------------
EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    Nodes,          \* Set of Raft replicas (e.g., {"n1", "n2", "n3"})
    MaxTerm,        \* Bounded model-checking term limit
    MaxLogLen,      \* Bounded model-checking log length
    Values          \* Set of client command values

VARIABLES
    currentTerm,    \* currentTerm[n] : current term of node n
    votedFor,       \* votedFor[n] : node voted for in currentTerm, or "none"
    role,           \* role[n] : "follower" | "pre_candidate" | "candidate" | "leader"
    log,            \* log[n] : Seq([term |-> t, val |-> v])
    commitIndex,    \* commitIndex[n] : highest committed index
    votesGranted,   \* votesGranted[n] : set of nodes that granted votes
    leaderOfTerm,   \* leaderOfTerm[t] : set of leaders elected in term t
    oldConfig,      \* oldConfig : C_old voter set
    newConfig,      \* newConfig : C_new voter set
    inJoint         \* inJoint : TRUE while in C_old,new joint consensus

vars == <<currentTerm, votedFor, role, log, commitIndex, votesGranted,
          leaderOfTerm, oldConfig, newConfig, inJoint>>

QuorumOf(S) == { Q \in SUBSET S : 2 * Cardinality(Q) > Cardinality(S) }

HasQuorum(granted) ==
    IF inJoint
    THEN (2 * Cardinality(granted \intersect oldConfig) > Cardinality(oldConfig))
         /\ (2 * Cardinality(granted \intersect newConfig) > Cardinality(newConfig))
    ELSE 2 * Cardinality(granted \intersect newConfig) > Cardinality(newConfig)

LogUpToDate(cLastTerm, cLastIdx, mLastTerm, mLastIdx) ==
    (cLastTerm > mLastTerm) \/ (cLastTerm = mLastTerm /\ cLastIdx >= mLastIdx)

LastTerm(l) == IF Len(l) = 0 THEN 0 ELSE l[Len(l)].term

Init ==
    /\ currentTerm = [n \in Nodes |-> 0]
    /\ votedFor = [n \in Nodes |-> "none"]
    /\ role = [n \in Nodes |-> "follower"]
    /\ log = [n \in Nodes |-> <<>>]
    /\ commitIndex = [n \in Nodes |-> 0]
    /\ votesGranted = [n \in Nodes |-> {}]
    /\ leaderOfTerm = [t \in 0..MaxTerm |-> {}]
    /\ oldConfig = Nodes
    /\ newConfig = Nodes
    /\ inJoint = FALSE

StartPreVote(n) ==
    /\ role[n] = "follower"
    /\ currentTerm[n] < MaxTerm
    /\ role' = [role EXCEPT ![n] = "pre_candidate"]
    /\ UNCHANGED <<currentTerm, votedFor, log, commitIndex, votesGranted,
                   leaderOfTerm, oldConfig, newConfig, inJoint>>

StartElection(n) ==
    /\ role[n] \in {"follower", "pre_candidate"}
    /\ currentTerm[n] < MaxTerm
    /\ LET t == currentTerm[n] + 1
       IN /\ currentTerm' = [currentTerm EXCEPT ![n] = t]
          /\ votedFor' = [votedFor EXCEPT ![n] = n]
          /\ role' = [role EXCEPT ![n] = "candidate"]
          /\ votesGranted' = [votesGranted EXCEPT ![n] = {n}]
    /\ UNCHANGED <<log, commitIndex, leaderOfTerm, oldConfig, newConfig, inJoint>>

GrantVote(v, c) ==
    /\ v # c
    /\ role[c] = "candidate"
    /\ currentTerm[c] >= currentTerm[v]
    /\ (currentTerm[c] > currentTerm[v] \/ votedFor[v] \in {"none", c})
    /\ LogUpToDate(LastTerm(log[c]), Len(log[c]), LastTerm(log[v]), Len(log[v]))
    /\ currentTerm' = [currentTerm EXCEPT ![v] = currentTerm[c]]
    /\ votedFor' = [votedFor EXCEPT ![v] = c]
    /\ role' = [role EXCEPT ![v] = "follower"]
    /\ votesGranted' = [votesGranted EXCEPT ![c] = votesGranted[c] \union {v}]
    /\ UNCHANGED <<log, commitIndex, leaderOfTerm, oldConfig, newConfig, inJoint>>

BecomeLeader(n) ==
    /\ role[n] = "candidate"
    /\ HasQuorum(votesGranted[n])
    /\ role' = [role EXCEPT ![n] = "leader"]
    /\ leaderOfTerm' = [leaderOfTerm EXCEPT ![currentTerm[n]] =
                        leaderOfTerm[currentTerm[n]] \union {n}]
    /\ UNCHANGED <<currentTerm, votedFor, log, commitIndex, votesGranted,
                   oldConfig, newConfig, inJoint>>

ClientAppend(n, val) ==
    /\ role[n] = "leader"
    /\ Len(log[n]) < MaxLogLen
    /\ log' = [log EXCEPT ![n] = Append(log[n], [term |-> currentTerm[n], val |-> val])]
    /\ UNCHANGED <<currentTerm, votedFor, role, commitIndex, votesGranted,
                   leaderOfTerm, oldConfig, newConfig, inJoint>>

ReplicateEntry(l, f) ==
    /\ l # f
    /\ role[l] = "leader"
    /\ currentTerm[l] >= currentTerm[f]
    /\ Len(log[l]) > Len(log[f])
    /\ LET nextIdx == Len(log[f]) + 1
       IN /\ (nextIdx = 1 \/ (Len(log[f]) >= 1 /\ log[f][nextIdx - 1].term = log[l][nextIdx - 1].term))
          /\ log' = [log EXCEPT ![f] = Append(log[f], log[l][nextIdx])]
          /\ currentTerm' = [currentTerm EXCEPT ![f] = currentTerm[l]]
          /\ role' = [role EXCEPT ![f] = "follower"]
          /\ votedFor' = [votedFor EXCEPT ![f] = IF currentTerm[l] > currentTerm[f] THEN "none" ELSE votedFor[f]]
    /\ UNCHANGED <<commitIndex, votesGranted, leaderOfTerm, oldConfig, newConfig, inJoint>>

\* Figure-8 commit rule: leader only commits entries from its currentTerm.
AdvanceCommit(l, idx) ==
    /\ role[l] = "leader"
    /\ idx > commitIndex[l]
    /\ idx <= Len(log[l])
    /\ log[l][idx].term = currentTerm[l]
    /\ LET replicated == { n \in Nodes : Len(log[n]) >= idx /\ log[n][idx].term = log[l][idx].term }
       IN HasQuorum(replicated)
    /\ commitIndex' = [commitIndex EXCEPT ![l] = idx]
    /\ UNCHANGED <<currentTerm, votedFor, role, log, votesGranted,
                   leaderOfTerm, oldConfig, newConfig, inJoint>>

EnterJointConsensus(nextVoters) ==
    /\ ~inJoint
    /\ nextVoters \subseteq Nodes
    /\ Cardinality(nextVoters) >= 1
    /\ oldConfig' = newConfig
    /\ newConfig' = nextVoters
    /\ inJoint' = TRUE
    /\ UNCHANGED <<currentTerm, votedFor, role, log, commitIndex, votesGranted, leaderOfTerm>>

FinalizeJointConsensus ==
    /\ inJoint
    /\ oldConfig' = newConfig
    /\ inJoint' = FALSE
    /\ UNCHANGED <<currentTerm, votedFor, role, log, commitIndex, votesGranted, leaderOfTerm, newConfig>>

Next ==
    \/ \E n \in Nodes : StartPreVote(n) \/ StartElection(n) \/ BecomeLeader(n)
    \/ \E v, c \in Nodes : GrantVote(v, c)
    \/ \E n \in Nodes, val \in Values : ClientAppend(n, val)
    \/ \E l, f \in Nodes : ReplicateEntry(l, f)
    \/ \E l \in Nodes, idx \in 1..MaxLogLen : AdvanceCommit(l, idx)
    \/ \E S \in SUBSET Nodes : EnterJointConsensus(S)
    \/ FinalizeJointConsensus

Spec == Init /\ [][Next]_vars

\* ---- Safety Invariants ----

ElectionSafety ==
    \A t \in 0..MaxTerm : Cardinality(leaderOfTerm[t]) <= 1

LogMatching ==
    \A a, b \in Nodes :
        \A i \in 1..MaxLogLen :
            (i <= Len(log[a]) /\ i <= Len(log[b]) /\ log[a][i].term = log[b][i].term)
            => log[a][i] = log[b][i]

LeaderCompleteness ==
    \A l, n \in Nodes :
        \A i \in 1..MaxLogLen :
            (role[l] = "leader" /\ i <= commitIndex[n] /\ currentTerm[l] >= log[n][i].term)
            => (i <= Len(log[l]) /\ log[l][i] = log[n][i])

StateMachineSafety ==
    \A a, b \in Nodes :
        \A i \in 1..MaxLogLen :
            (i <= commitIndex[a] /\ i <= commitIndex[b])
            => log[a][i] = log[b][i]

JointQuorumOverlap ==
    inJoint =>
        \A q1, q2 \in SUBSET (oldConfig \union newConfig) :
            (HasQuorum(q1) /\ HasQuorum(q2))
            => (q1 \intersect q2 \intersect oldConfig # {} /\ q1 \intersect q2 \intersect newConfig # {})

=============================================================================
