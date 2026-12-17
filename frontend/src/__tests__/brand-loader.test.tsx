import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DashboardLoader, SIGN_IN_LOADER_MS } from "../components/BrandLoader";

let status = "authenticated";
vi.mock("../contexts/AuthContext", () => ({ useAuth: () => ({ status }) }));

function setup(minVisibleMs = SIGN_IN_LOADER_MS) {
  const qc = new QueryClient();
  const onDone = vi.fn();
  render(
    <QueryClientProvider client={qc}>
      <DashboardLoader minVisibleMs={minVisibleMs} onDone={onDone} />
    </QueryClientProvider>
  );
  return { qc, onDone };
}

const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("DashboardLoader", () => {
  beforeEach(() => {
    status = "authenticated";
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("stays for the minimum time even when data is already loaded", async () => {
    const { qc, onDone } = setup();
    act(() => void qc.setQueryData(["dashboard-stats"], {}));
    await advance(1100);
    expect(screen.getByTestId("brand-loader")).toHaveAttribute("data-leaving", "false");
    await advance(200);
    expect(screen.getByTestId("brand-loader")).toHaveAttribute("data-leaving", "true");
    await advance(300);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("waits for slow data, then closes", async () => {
    const { qc, onDone } = setup();
    await advance(5000);
    expect(onDone).not.toHaveBeenCalled();
    act(() => void qc.setQueryData(["dashboard-stats"], {}));
    await advance(10);
    await advance(300);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("closes when the dashboard request fails", async () => {
    const { qc, onDone } = setup();
    const failed = qc
      .fetchQuery({ queryKey: ["dashboard-stats"], queryFn: () => Promise.reject(new Error("down")), retry: false })
      .catch(() => undefined);
    await advance(1300);
    await failed;
    await advance(400);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("has no minimum time when the dashboard is opened directly", async () => {
    const { qc, onDone } = setup(0);
    act(() => void qc.setQueryData(["dashboard-stats"], {}));
    await advance(10);
    await advance(300);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("clears for signed-out visitors so they can reach the sign-in form", async () => {
    status = "unauthenticated";
    const { onDone } = setup(0);
    await advance(300);
    expect(onDone).toHaveBeenCalledTimes(1);
  });

  it("never blocks the app for longer than the safety limit", async () => {
    const { onDone } = setup();
    await advance(10_000);
    await advance(300);
    expect(onDone).toHaveBeenCalledTimes(1);
  });
});
