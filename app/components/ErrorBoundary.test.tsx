import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const reportError = vi.fn();
vi.mock("@/lib/errorReporter", () => ({
  reportError: (...args: unknown[]) => reportError(...args),
}));

const paneState = vi.hoisted(() => ({ crashFan: null as number | null }));
vi.mock("@/components/chat/FanList", () => ({
  FanList: () => <div data-testid="fan-list">Inbox List</div>,
}));
vi.mock("@/components/group/GroupPane", () => ({
  GroupPane: ({ fanId }: { fanId: number | string }) => {
    if (fanId === paneState.crashFan) throw new Error(`pane ${fanId} exploded`);
    return <div data-testid={`pane-${fanId}`}>Pane {fanId}</div>;
  },
}));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));
vi.mock("@/components/chat/LazyFanList", () => ({
  LazyFanList: () => <div data-testid="mp-fan-list">MP Fan List</div>,
  warmFanList: () => {},
}));
vi.mock("@/components/chat/LazyChatSurface", () => ({
  LazyChatSurface: ({ fanId }: { fanId: number | string }) => {
    if (fanId === paneState.crashFan) throw new Error(`chat ${fanId} exploded`);
    return <div data-testid={`chat-${fanId}`}>Chat {fanId}</div>;
  },
  preloadChatSurface: () => {},
}));
vi.mock("@/components/chat/WindowHeader", () => ({ WindowHeader: () => <div data-testid="win-hdr" /> }));
vi.mock("@/components/chat/FanTabsRow", () => ({ FanTabsRow: () => <div data-testid="fan-tabs" /> }));
vi.mock("@/components/chat/useCreatorTabs", () => ({ useCreatorTabs: () => ({ ready: true, reopen: vi.fn() }) }));
vi.mock("@/components/chat/useFanTabs", () => ({
  FAN_TABS_FULL_LABEL: "full",
  fanTabKey: (a: string, f: number | string) => `${a}:${f}`,
  useFanTabs: () => ({ tabs: [], open: vi.fn(), close: vi.fn(), employeeKey: null }),
  useFanTabsCloseRule: () => {},
}));
vi.mock("@/hooks/useAccounts", () => ({
  fromThisPage: () => true,
  useAccounts: () => ({
    data: { accounts: [{ id: "100000001" }] },
    dataUpdatedAt: Date.now(),
    isPending: false,
    isPlaceholderData: false,
    isError: false,
  }),
  usePlatformAccounts: () => [],
}));
vi.mock("@/hooks/useAccountRow", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useAccountRow")>()),
  rowCan: () => false,
  useAccountRows: () => () => undefined,
}));
vi.mock("@/hooks/usePickAllModels", () => ({ usePickAllModels: () => ({ pickAll: true }) }));
vi.mock("@/hooks/useMsgNotif", () => ({ useMsgNotif: () => {} }));
vi.mock("@/hooks/useInboxPickGate", () => ({ useInboxNotificationPick: () => () => {} }));
vi.mock("@/hooks/useAccountVaultWarm", () => ({ useAccountVaultWarm: () => () => {} }));
vi.mock("@/hooks/useFan", () => ({ useFan: () => ({ data: undefined, isFetched: true }) }));
vi.mock("@/hooks/useBlurMode", () => ({ useSfw: () => [false, () => {}] }));
vi.mock("@/hooks/useHotkeys", () => ({ useHotkeys: () => {} }));
vi.mock("@/contexts/ModelGroupContext", () => ({
  useModelGroups: () => ({ includes: () => true, roster: [], rosterPending: false }),
}));
vi.mock("@/contexts/PageCreatorContext", () => ({ usePageCreator: () => {} }));

import { renderWithProviders } from "@/test-utils";
import { ScopeProvider } from "@/contexts/ScopeContext";
import { ErrorBoundary } from "./ErrorBoundary";
import GroupChatPage from "@/app/group/page";
import { MessagesPro } from "@/components/chat/MessagesPro";

function Boom({ shouldThrow, label = "ok" }: { shouldThrow: boolean; label?: string }) {
  if (shouldThrow) throw new Error("widget crashed");
  return <div>{label}</div>;
}

let consoleError: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  paneState.crashFan = null;
  reportError.mockClear();
  consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  cleanup();
  consoleError.mockRestore();
});

describe("ErrorBoundary scoping and recovery", () => {
  it("supports silent fallback={null} for non-essential overlays while still reporting the error", () => {
    render(
      <ErrorBoundary scope="root">
        <div>Main Chat</div>
        <ErrorBoundary scope="money-rail" fallback={null}>
          <Boom shouldThrow />
        </ErrorBoundary>
      </ErrorBoundary>,
    );
    expect(screen.getByText("Main Chat")).toBeInTheDocument();
    expect(screen.queryByText("Something broke.")).toBeNull();
    expect(reportError).toHaveBeenCalledWith(
      expect.objectContaining({ message: "widget crashed" }),
      "react-render",
      expect.objectContaining({ scope: "money-rail" }),
    );
  });

  it("resets automatically when resetKey changes", () => {
    const { rerender } = render(
      <ErrorBoundary scope="page" resetKey="/a">
        <Boom shouldThrow />
      </ErrorBoundary>,
    );
    expect(screen.getByText("Something broke.")).toBeInTheDocument();

    rerender(
      <ErrorBoundary scope="page" resetKey="/b">
        <Boom shouldThrow={false} label="Recovered page" />
      </ErrorBoundary>,
    );
    expect(screen.getByText("Recovered page")).toBeInTheDocument();
  });

  it("Try again button recovers after transient render throw", () => {
    let broken = true;
    function Flaky() {
      if (broken) throw new Error("once");
      return <div>Back up</div>;
    }
    render(
      <ErrorBoundary scope="panel" compact>
        <Flaky />
      </ErrorBoundary>,
    );
    expect(screen.getByText("Something broke.")).toBeInTheDocument();
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(screen.getByText("Back up")).toBeInTheDocument();
  });

  it("in /group split view, one crashing GroupPane fails alone while sibling panes and FanList stay alive", async () => {
    paneState.crashFan = 200000001;
    window.history.replaceState(null, "", "/group?slots=100000001:200000001,100000001:200000002");
    renderWithProviders(
      <ErrorBoundary scope="root">
        <GroupChatPage />
      </ErrorBoundary>,
    );
    expect(await screen.findByTestId("pane-200000002")).toBeInTheDocument();
    expect(screen.getByTestId("fan-list")).toBeInTheDocument();
    expect(document.querySelector('[data-error-boundary="group-pane"]')).not.toBeNull();
    expect(document.querySelector('[data-error-boundary="root"]')).toBeNull();
    expect(reportError).toHaveBeenCalledWith(
      expect.objectContaining({ message: "pane 200000001 exploded" }),
      "react-render",
      expect.objectContaining({ scope: "group-pane" }),
    );
  });

  it("in MessagesPro, a crashing ChatSurface fails alone while FanList and WindowHeader stay alive", () => {
    paneState.crashFan = 200000001;
    renderWithProviders(
      <ScopeProvider>
        <ErrorBoundary scope="root">
          <MessagesPro deepLink={{ accountId: "100000001", fanId: 200000001 }} />
        </ErrorBoundary>
      </ScopeProvider>,
    );
    expect(screen.getByTestId("mp-fan-list")).toBeInTheDocument();
    expect(screen.getByTestId("win-hdr")).toBeInTheDocument();
    expect(document.querySelector('[data-error-boundary="chat-surface"]')).not.toBeNull();
    expect(document.querySelector('[data-error-boundary="root"]')).toBeNull();
    expect(reportError).toHaveBeenCalledWith(
      expect.objectContaining({ message: "chat 200000001 exploded" }),
      "react-render",
      expect.objectContaining({ scope: "chat-surface" }),
    );
  });
});
