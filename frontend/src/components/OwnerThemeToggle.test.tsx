// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { OwnerThemeToggle } from "./OwnerThemeToggle";

describe("OwnerThemeToggle", () => {
  it("offers light mode while dark", () => {
    render(<OwnerThemeToggle theme="dark" onToggle={vi.fn()} />);

    const button = screen.getByRole("button", { name: "Switch to light mode" });
    expect(button).toHaveAttribute("title", "Switch to light mode");
    // The sun is the only icon drawn with a circle.
    expect(button.querySelector("circle")).not.toBeNull();
  });

  it("offers dark mode while light", () => {
    render(<OwnerThemeToggle theme="light" onToggle={vi.fn()} />);

    const button = screen.getByRole("button", { name: "Switch to dark mode" });
    expect(button).toHaveAttribute("title", "Switch to dark mode");
    expect(button.querySelector("circle")).toBeNull();
  });

  it("calls onToggle once per click", async () => {
    const onToggle = vi.fn();
    render(<OwnerThemeToggle theme="dark" onToggle={onToggle} />);

    await userEvent.click(screen.getByRole("button"));

    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it("does not toggle until clicked", () => {
    const onToggle = vi.fn();
    render(<OwnerThemeToggle theme="light" onToggle={onToggle} />);

    expect(onToggle).not.toHaveBeenCalled();
  });
});
