-------------------------- MODULE WalCrashRecovery --------------------------
EXTENDS Naturals, Sequences, FiniteSets, TLC

CONSTANTS
    MaxSeq          \* Bounded WAL commit sequence count

VARIABLES
    walBuf,         \* Unflushed in-memory WAL sequence
    walDisk,        \* Durable fsynced WAL prefix on disk
    ackedSeq,       \* Highest sequence acknowledged to client
    tornTail,       \* TRUE if an unflushed torn record sits past walDisk
    activeSlot,     \* Double-slot manifest active slot: 0 or 1
    slot0,          \* Checkpoint sequence stored in manifest slot 0
    slot1,          \* Checkpoint sequence stored in manifest slot 1
    crashed         \* TRUE if node is crashed pending recovery

vars == <<walBuf, walDisk, ackedSeq, tornTail, activeSlot, slot0, slot1, crashed>>

ActiveCkpt == IF activeSlot = 0 THEN slot0 ELSE slot1

Init ==
    /\ walBuf = 0
    /\ walDisk = 0
    /\ ackedSeq = 0
    /\ tornTail = FALSE
    /\ activeSlot = 0
    /\ slot0 = 0
    /\ slot1 = 0
    /\ crashed = FALSE

AppendBuf ==
    /\ ~crashed
    /\ walBuf < MaxSeq
    /\ walBuf' = walBuf + 1
    /\ UNCHANGED <<walDisk, ackedSeq, tornTail, activeSlot, slot0, slot1, crashed>>

Fdatasync ==
    /\ ~crashed
    /\ walDisk < walBuf
    /\ walDisk' = walBuf
    /\ tornTail' = FALSE
    /\ UNCHANGED <<walBuf, ackedSeq, activeSlot, slot0, slot1, crashed>>

AckClient ==
    /\ ~crashed
    /\ ackedSeq < walDisk
    /\ ackedSeq' = walDisk
    /\ UNCHANGED <<walBuf, walDisk, tornTail, activeSlot, slot0, slot1, crashed>>

CheckpointDoubleSlot ==
    /\ ~crashed
    /\ walDisk > ActiveCkpt
    /\ IF activeSlot = 0
       THEN /\ slot1' = walDisk
            /\ activeSlot' = 1
            /\ UNCHANGED slot0
       ELSE /\ slot0' = walDisk
            /\ activeSlot' = 0
            /\ UNCHANGED slot1
    /\ UNCHANGED <<walBuf, walDisk, ackedSeq, tornTail, crashed>>

Crash ==
    /\ ~crashed
    /\ crashed' = TRUE
    /\ tornTail' = (walBuf > walDisk)
    /\ walBuf' = walDisk
    /\ UNCHANGED <<walDisk, ackedSeq, activeSlot, slot0, slot1>>

Recover ==
    /\ crashed
    /\ crashed' = FALSE
    /\ tornTail' = FALSE
    /\ walBuf' = walDisk
    /\ UNCHANGED <<walDisk, ackedSeq, activeSlot, slot0, slot1>>

Next ==
    \/ AppendBuf
    \/ Fdatasync
    \/ AckClient
    \/ CheckpointDoubleSlot
    \/ Crash
    \/ Recover

Spec == Init /\ [][Next]_vars

\* ---- Safety Invariants ----

AckedCommitDurability ==
    ackedSeq <= walDisk

PrefixConsistency ==
    walDisk <= walBuf \/ crashed

ManifestAtomicity ==
    ActiveCkpt <= walDisk /\ (slot0 <= walDisk /\ slot1 <= walDisk)

=============================================================================
