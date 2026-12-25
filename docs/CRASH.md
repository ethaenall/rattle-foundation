# What is on the disk after a power cut

A Rattle contract speaks of the system calls that a program makes. It doesn't say what stays on the disk if the power fails. `rattle/logic/linux/disk` is a model of that, for files and folders on Linux. This page says what the model assumes, what is proved in it, and what is only tested.

No contract, verdict or theorem of the compiler uses the model. The programs in it are transcripts: their calls were written out by hand from the Rust in `stack/`. So these are proofs about the transcripts, and not about the Rust source.

## The model

A file has the bytes that the last `fsync` left, and each content that it has had since. A crash leaves some mix of those. A folder has the names that the last `fsync` left, and the changes of names since. A crash keeps some of those changes. What a crash may do is open, except for these seven rules.

| Rule | What it says | Source |
|---|---|---|
| A1 | A file's size after a crash lies between sizes that it had since the last `fsync`. | [ext4], "Data Mode"; [XFS size]; [Bornholt] for the sizes in between |
| A2 | Each byte is one that the file had in that place since then, or zero past the end of a version. | [Bornholt] saw such zeros on ext4; [Pillai], table 1, for tears and order |
| A3 | The changes of names that one call makes stay all or not at all, so a rename is never half done. | [Pillai], section 2.2.1, which observed it; [XFS log], section 1.9.3 |
| A4 | No name changes unless a call asked for it. | [ext4], on `commit=` |
| A5 | After an `fsync` of a file that succeeds, a crash leaves the content of that time. | [fsync] |
| A6 | After an `fsync` of a folder that succeeds, a crash leaves the names of that time. | [fsync] |
| A7 | A new file whose name stays is there, and starts empty. | [XFS log], sections 1.4 and 1.9.3; for ext4, inferred from "Data Mode" in [ext4] |

A3 and A7 are the weakest. For A3 the study found no exception, but no manual promises it. For A7 on ext4 no source says it outright.

These would be wrong to rely on, and the model doesn't have them: that a rename flushes the file ([Ts'o]: "it never was a guarantee"), that an `fsync` of a file keeps its name, and that writes reach the disk in order.

The model doesn't cover:

- ext4 with `data=writeback`, where old blocks may show up in a file;
- file systems other than ext4 and xfs on a local disk;
- a disk that says that a flush is done when it isn't;
- a disk that harms the bytes beside those it is writing. An `append` writes the sector again that holds the last synced bytes, and by A2 they stay as they are. SQLite calls this [powersafe overwrite][psow];
- the name of the folder itself. A folder that was just made can be lost, with all that is in it, until the folder above it is flushed. Neither `stack/db` nor `stack/jobs` does that, so make the folder, and flush the one above, before the first `Ok` has to count;
- a `write` or an `fsync` that fails, and any call but `close` that fails with EIO (the model has no answer then, so nothing is claimed);
- the rename of a folder, or of a file from one folder to another (no answer either);
- a file with two names, a file written by two programs, and calls of two threads that overlap, for the model takes the calls in the order of their answers;
- bytes that go bad later.

## What is proved

Each row names its theorem, below `rattle/logic/linux/disk`.

| Row | Claim | Theorem | Rules |
|---|---|---|---|
| P1 | Write a new file, flush it, rename it over the old one, flush the folder: after a crash at any point the name has its old bytes or all of the new ones. | `replace_is_old_or_new` in `src/Replace.antt` | A1 to A5, A7 |
| P2 | Once those calls have returned, the new bytes are there after any later crash. | `replace_is_durable` and `holds_after_a_crash` in `src/Replace.antt` | A1 to A7 |
| P3 | A crash during an `fsync` leaves nothing that a crash before it couldn't. | `flushing_a_file_allows_no_more` and `flushing_a_folder_allows_no_more` in `src/Lemmas.antt` | |
| P4 | The calls of a trace, with any number of short writes, ask the disk for just the steps of P1. | `replace_asks` in `calls/src/Program.antt` | |
| P5 | `Database::save` in `stack/db`: after a crash at any point, `open` gives the old tables or the new ones. Once `save` has returned `Ok`, it gives the new ones after any later crash. | `save_is_safe` and `keeps_opens` in `programs/src/Store.antt` | A1 to A7 |
| P6 | A `save` that stops at a write keeps the old tables. One that fails at the folder, after the rename, leaves the old tables or the new ones. | `a_failed_save_keeps_the_old` and `an_error_at_the_folder` in `programs/src/Store.antt` | A1 to A5, A7 |
| P7 | `append` in `stack/jobs`: after a crash at any point the synced bytes are whole. Behind them is at most the record on its way, with each byte its own or zero. Once `append` has returned, the record is synced. | `append_is_safe` in `programs/src/Log.antt` | A1 to A5 |
| P8 | What `open` does to the file, to cut a torn record off or to flush a whole one, leaves just the whole records, synced. A crash during it does no harm. | `cut_is_safe` and `flush_of_a_whole_one_is_safe` in `programs/src/Log.antt` | A1 to A5 |
| P9 | `compact` is old or new, and new once it has returned. | `compact_is_old_or_new` in `programs/src/Log.antt` | A1 to A7 |
| P10 | After a crash at any point of `append`, `replay` gives the records that were synced, or those and the new one, and doesn't refuse the file, if no torn body has the checksum of the record (`Detects`, below). That does not hold for most records of more than a few dozen bytes, so for a real record this is a chance of about 2^-32 per way of tearing, and not a proof. | `append_recovers` in `programs/src/Replay.antt` | A1 to A5 |
| P11 | A record with a wrong checksum and anything after it is refused, and not cut. | `a_wrong_sum_before_more` and `damage_is_refused` in `programs/src/Replay.antt` | |

P5 and P6 are about one call of `save`. That a `Database` calls it again after an error that came after the rename, even when its tables are unchanged, is not proved: it is T8.

The theorems look at the disk before and after each call, and not during one. A crash during a call is covered all the same: for an `fsync` by the point before it (P3), and for any other call by the point after it, since each byte is then the old one or the new one, the size lies between the two, and a change of names is whole (A3). That last part is read off the model, and no lemma says it.

P5 has premises beyond the rules. The old file and its name are on the disk already (`Keeps old`). That is so after a `save` that returned `Ok`, and when there never was a file. It isn't so for a file that was just copied there, or when a process was killed between the rename and the flush of the folder: `Database::open` flushes nothing, where `Durable::open` flushes the file and the folder. A power cut during the next `save` may then leave something older than what `open` read, or a copy that isn't whole and is refused. `decode` undoes `encode`, which the crate tests. The folder that `save` opens is the one that holds the file: the path's own folder part, or `.` if it has none. And the partial file isn't the database's own file under another name. `save` removes a partial file that is a link or has a second name, so what is left of this premise is a database whose own path is a link to the partial file. In P6, for an `fsync` of the folder that fails, the disk is taken as it was when that call came.

The transcript of `save` leaves out some calls. The look at what stands in the place of the new file, and the calls about permissions, change no name and no byte: the transcript opens the new file with mode 0666, the program with 0600, and then the program gives it the permissions of the old one. If a link stands there, or a file with a second name, `save` removes it first, and no theorem speaks of a crash around that call. `compact` does the same, and P9 is about its steps on the disk from the new file on.

P10 has two premises about the record that was on its way:

- The checksum catches a torn body: no part of the record with the full length has the checksum that stands before it, unless it is the whole record (`Detects`). The checksum is FNV-1a with 32 bits. For a record of more than a few dozen bytes some torn body has the checksum that stands before it: a record of 82 bytes, with a 60-byte payload, has 245 such tears among the 2^40 that were tried. `Detects` is then false for that record, and P10 says nothing about it. For the short ones it can be tried out: of the records with the tags 2 to 5 (`done`, `failed`, the next id, `forget`) and an id up to 2,000,000, it is true for each. What holds for a real record is a chance, about 2^-32 for each way that a crash can tear it, and no proof here covers that.
- The payload holds no bytes that are a whole record by themselves (`HoldsNone`). If it does, and the crash also tore the record's length, `open` refuses the file. It can't tell such a payload from a record that was synced.

## What `open` gives up

`stack/jobs` cuts a last record that isn't whole. A last record that was synced, and that a bad disk damaged later, looks the same, and is cut too. The only sign of it is the number of bytes that `cut_bytes` gives after `open`. A damaged record with a whole one after it is refused.

After a write or a flush that fails, the queue answers no more calls until it is opened again (T6). The model says nothing about what is on the disk then. Linux may drop the bytes that it couldn't write and still show them to a reader, so a queue that is opened again may read a record that isn't on the disk. Records added behind it can then make a later `open` refuse the file, for a hole stands in front of them. To restart the process alone doesn't help, since it is the system that keeps showing those bytes ([Rebello], finding 8). So after such an error open the queue again and call `compact` before anything else: it writes the jobs to a new file and flushes that. PostgreSQL treats a failed `fsync` as fatal ([PgFsync]), and then writes the data again from its log ([Rebello], section 2).

On Windows a folder can't be flushed. There `Ok` from `stack/db` or `stack/jobs` means that the file is flushed and in place, and a power cut may still undo the rename.

## What is only tested

| Row | What | Where |
|---|---|---|
| T1 | A process killed at 24 points while it commits: its tables are then the last ones that it reported, or those with one more row. | `stack/db/src/crash_tests.rs` |
| T2 | A process killed at 24 points while it adds jobs and compacts: no job that it reported is lost. | `a_kill_loses_no_job_that_was_added` in `stack/jobs/src/durable_tests.rs` |
| T3 | A log cut at any byte of its last record, or with zeros behind it or in its last record, opens with the records before. | `a_torn_last_record_is_dropped_at_every_truncation`, `a_long_tail_of_zeros_is_cut_off` and `a_last_record_with_any_bytes_zero_is_cut` in `stack/jobs/src/durable_tests.rs` |
| T4 | Each rule is needed, and a model in which every write lasts at once is refused. So are programs with a flush left out or in the wrong place, and a `replay` that cuts too much or too little. | `tests/planted.py` |
| T5 | A commit whose folder can't be flushed is an error. | `a_commit_whose_folder_cant_be_flushed_is_an_error` in `stack/db/src/crash_tests.rs` |
| T6 | After a flush that fails, or the rename in `compact`, a queue answers no more calls. POSIX lets a rename that ends in EIO have changed the name all the same. | `a_failed_flush_ends_the_queue` in `stack/jobs/src/durable_tests.rs` |
| T7 | A damaged last record is cut and reported, and one before others is refused. | `a_damaged_last_record_is_cut_and_reported` and `a_damaged_length_before_other_records_is_refused` in `stack/jobs/src/durable_tests.rs` |
| T8 | After a commit that says it may not be durable, the file has the new tables and the handle the old ones. After one that failed at the rename it may have them. Until a write has gone through whole, every COMMIT, every statement outside BEGIN that changes something, and every ROLLBACK writes its tables, even when nothing changed in memory, and says `Ok` only when that write went through. A ROLLBACK that can't write ends the transaction and gives an error. | `a_commit_after_a_commit_that_may_not_be_durable_writes_the_file`, `a_commit_that_changes_nothing_writes_over_the_file_when_the_disk_is_back`, `a_statement_after_one_that_may_not_be_durable_writes_the_file`, `a_statement_that_changes_nothing_writes_over_the_file_when_the_disk_is_back`, `a_rollback_after_a_commit_that_may_not_be_durable_undoes_the_file`, `a_rollback_that_cant_undo_the_file_says_so_and_ends_the_transaction`, `a_rollback_after_a_rename_that_failed_writes_the_file` and `a_write_that_goes_through_ends_the_rewriting` in `stack/db/src/crash_tests.rs` |

A killed process isn't a power cut: the system keeps what was written, flushed or not. T1 and T2 test the order of the calls, and not the disk. No test here cuts the power, or replays what a real file system wrote.

## To check it

From the repository, with `antt` in `PATH` and the bootstrap's `build/call-table` in place (`calls` and `programs` need it):

```
antt check --no-cache rattle/logic/linux/disk/programs/src
python3 rattle/logic/linux/disk/tests/planted.py model
stack/test.sh db jobs
```

Bazel checks the libraries too: `bazel test //logic/linux/disk/...` in `rattle/`.

[fsync]: https://man7.org/linux/man-pages/man2/fsync.2.html
[ext4]: https://docs.kernel.org/admin-guide/ext4.html
[XFS log]: https://kernel.org/doc/html/latest/filesystems/xfs/xfs-delayed-logging-design.html
[XFS size]: http://www.mail-archive.com/git-commits-head@vger.kernel.org/msg12249.html
[Pillai]: https://files.usenix.org/s3fs-public/cdn/osdi14-paper-pillai.pdf
[Bornholt]: https://doi.org/10.1145/2954680.2872406
[Ts'o]: https://lists.openwall.net/linux-kernel/2022/09/01/1102
[PgFsync]: https://wiki.postgresql.org/wiki/Fsync_Errors
[Rebello]: https://www.usenix.org/system/files/atc20-rebello.pdf
[psow]: https://www.sqlite.org/psow.html
