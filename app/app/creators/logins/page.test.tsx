import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/setup/LoginQueueCard", () => ({ default: () => <div>queue</div> }));

import Page from "./page";

afterEach(cleanup);

describe("Paste logins page", () => {
  it("stretches the background to fill the viewport height", async () => {
    render(await Page({ searchParams: Promise.resolve({}) }));
    expect(screen.getByText("queue").closest(".bg-hb-bg")).toHaveClass("min-h-full");
  });
});
