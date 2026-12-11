import { useEffect, useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { usePoll } from "./usePoll";

// 在 Node 中记录 hook 的状态更新和挂载效果，定时器与读取逻辑照常运行。
vi.mock("react", () => ({
  useCallback: (fn: unknown) => fn,
  useEffect: vi.fn(),
  useRef: (current: unknown) => ({ current }),
  useState: vi.fn(),
}));

type Intake = { status: "drafting" | "drafted" };

function mount(load: () => Promise<Intake>) {
  let data: Intake | null = null;
  let error: string | null = null;
  const render = () => {
    vi.mocked(useState)
      .mockReturnValueOnce([data, (next: unknown) => { data = next as Intake | null; }])
      .mockReturnValueOnce([error, (next: unknown) => { error = next as string | null; }]);
    return usePoll(load, (intake) => intake.status === "drafting", 1500, "intake-1");
  };
  const { refresh } = render();
  const unmount = vi.mocked(useEffect).mock.calls[0]?.[0]();
  return { render, refresh, unmount };
}

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

it("整理轮询遇到一次请求失败后继续读取，直到整理完成", async () => {
  vi.useFakeTimers();
  const load = vi.fn<() => Promise<Intake>>()
    .mockResolvedValueOnce({ status: "drafting" })
    .mockRejectedValueOnce(new Error("临时断线"))
    .mockResolvedValueOnce({ status: "drafted" });
  const { render, unmount } = mount(load);

  await vi.advanceTimersByTimeAsync(0);
  expect(render().data?.status).toBe("drafting");
  await vi.advanceTimersByTimeAsync(1500);
  expect(load).toHaveBeenCalledTimes(2);
  await vi.advanceTimersByTimeAsync(1500);
  expect(render()).toMatchObject({ data: { status: "drafted" }, error: null });
  expect(load).toHaveBeenCalledTimes(3);
  expect(vi.getTimerCount()).toBe(0);
  unmount?.();
});

it("连续失败五次后停止，重新读取恢复轮询，卸载时取消定时器", async () => {
  vi.useFakeTimers();
  const load = vi.fn<() => Promise<Intake>>().mockRejectedValue(new Error("无法连接"));
  const { render, refresh, unmount } = mount(load);

  for (const [index, delay] of [1500, 3000, 6000, 10_000].entries()) {
    await vi.advanceTimersByTimeAsync(delay - 1);
    expect(load).toHaveBeenCalledTimes(index + 1);
    expect(render().error).toBeNull();
    await vi.advanceTimersByTimeAsync(1);
  }
  expect(load).toHaveBeenCalledTimes(5);
  expect(render().error).toBe("无法连接");
  expect(vi.getTimerCount()).toBe(0);

  load.mockResolvedValueOnce({ status: "drafting" });
  await refresh();
  expect(render()).toMatchObject({ data: { status: "drafting" }, error: null });
  expect(vi.getTimerCount()).toBe(1);
  unmount?.();
  expect(vi.getTimerCount()).toBe(0);
});
