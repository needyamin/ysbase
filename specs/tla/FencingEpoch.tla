---------------------------- MODULE FencingEpoch ----------------------------
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    Nodes,          \* Candidate primary nodes
    MaxEpoch,       \* Bounded fencing epoch
    MaxTime         \* Bounded monotonic lease clock

VARIABLES
    leader,         \* Current witness-approved leader
    epoch,          \* Current monotonic fencing epoch
    prevEpoch,      \* Previous epoch (for monotonicity check)
    leaseUntil,     \* Monotonic deadline of active lease
    now,            \* Monotonic witness clock
    partitioned,    \* Set of partitioned nodes
    ackedWrites     \* Set of [node |-> n, epoch |-> e] accepted writes

vars == <<leader, epoch, prevEpoch, leaseUntil, now, partitioned, ackedWrites>>

Init ==
    /\ leader = "n1"
    /\ epoch = 1
    /\ prevEpoch = 1
    /\ leaseUntil = 2
    /\ now = 0
    /\ partitioned = {}
    /\ ackedWrites = {}

Tick ==
    /\ now < MaxTime
    /\ now' = now + 1
    /\ UNCHANGED <<leader, epoch, prevEpoch, leaseUntil, partitioned, ackedWrites>>

Partition(n) ==
    /\ n \notin partitioned
    /\ partitioned' = partitioned \union {n}
    /\ UNCHANGED <<leader, epoch, prevEpoch, leaseUntil, now, ackedWrites>>

Heal(n) ==
    /\ n \in partitioned
    /\ partitioned' = partitioned \setminus {n}
    /\ UNCHANGED <<leader, epoch, prevEpoch, leaseUntil, now, ackedWrites>>

Promote(n) ==
    /\ n \notin partitioned
    /\ epoch < MaxEpoch
    /\ prevEpoch' = epoch
    /\ epoch' = epoch + 1
    /\ leader' = n
    /\ leaseUntil' = now + 2
    /\ UNCHANGED <<now, partitioned, ackedWrites>>

AcceptWrite(n, e) ==
    /\ n \notin partitioned
    /\ n = leader
    /\ e = epoch
    /\ now < leaseUntil
    /\ ackedWrites' = ackedWrites \union {[node |-> n, epoch |-> e]}
    /\ UNCHANGED <<leader, epoch, prevEpoch, leaseUntil, now, partitioned>>

Next ==
    \/ Tick
    \/ \E n \in Nodes : Partition(n) \/ Heal(n) \/ Promote(n)
    \/ \E n \in Nodes, e \in 1..MaxEpoch : AcceptWrite(n, e)

Spec == Init /\ [][Next]_vars

\* ---- Safety Invariants ----

MonotonicEpoch ==
    epoch >= prevEpoch /\ epoch >= 1

NoSplitBrain ==
    \A w1, w2 \in ackedWrites :
        w1.epoch = w2.epoch => w1.node = w2.node

StaleEpochFenced ==
    \A w \in ackedWrites :
        w.epoch <= epoch

=============================================================================
