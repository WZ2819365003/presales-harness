import { describe, expect, it, vi } from "vitest";
import { clearCache, load, noteStatus, stored } from "./runCache";

describe("runCache", () => {
  it("merges concurrent requests and refetches running tasks", async () => {
    await clearCache();
    const fetcher = vi.fn(async () => ({ n: 1 }));
    await Promise.all([load("outputs:R1", fetcher), load("outputs:R1", fetcher)]);
    expect(fetcher).toHaveBeenCalledTimes(1);
    await load("outputs:R1", fetcher); // 进行中：每次照常取
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it("fetches a delivered run once per page and keeps it after leaving", async () => {
    await clearCache();
    const fetcher = vi.fn(async () => ({ n: 2 }));
    noteStatus("R2", "delivered");
    await load("outputs:R2", fetcher);
    await load("outputs:R2", fetcher);
    await load("outputs:R2", fetcher);
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(await stored("outputs:R2")).toEqual({ n: 2 });
  });

  it("forgets everything on clear", async () => {
    noteStatus("R3", "delivered");
    await load("run:R3", async () => ({ status: "delivered" }));
    await clearCache();
    expect(await stored("run:R3")).toBeUndefined();
  });
});
