import { expect, it } from "vitest";
import { kept, type Job } from "./jobs";

const job = (id: number, state: Job["state"]): Job => ({
  id,
  label: `job ${id}`,
  state,
  started: id,
});

it("never drops a running job to make room, only ended ones", () => {
  // Newest first: eight long-running jobs started after one that is still running.
  const jobs = [
    ...Array.from({ length: 9 }, (_, i) => job(20 - i, "running")),
    job(3, "done"),
    job(2, "failed"),
  ];
  expect(kept(jobs, 8)).toHaveLength(11);
  const ended = Array.from({ length: 10 }, (_, i) => job(10 - i, "done"));
  const both = kept([job(99, "running"), ...ended], 8);
  expect(both.map((one) => one.id)).toEqual([99, 10, 9, 8, 7, 6, 5, 4, 3]);
});
