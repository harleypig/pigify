// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { Playlist } from "../services/api";

const updatePlaylistDetails = vi.fn();
vi.mock("../services/api", () => ({
  apiService: {
    updatePlaylistDetails: (...a: unknown[]) => updatePlaylistDetails(...a),
  },
}));

import EditPlaylistInfo from "./EditPlaylistInfo";

const PLAYLIST: Playlist = {
  id: "pl1",
  name: "Road Trip",
  description: "Long drives",
  images: [],
  owner: "me",
  track_count: 12,
  public: false,
};

function renderDialog() {
  const onClose = vi.fn();
  const onSaved = vi.fn();
  render(
    <EditPlaylistInfo
      playlist={PLAYLIST}
      onClose={onClose}
      onSaved={onSaved}
    />,
  );
  return { onClose, onSaved };
}

describe("EditPlaylistInfo", () => {
  it("opens with the playlist's details and the name field focused", () => {
    renderDialog();

    const name = screen.getByLabelText("Name");
    expect(name).toHaveValue("Road Trip");
    expect(name).toHaveFocus();
    expect(screen.getByLabelText("Description")).toHaveValue("Long drives");
  });

  it("keeps Save disabled until something changes", async () => {
    renderDialog();
    const save = screen.getByRole("button", { name: "Save" });
    expect(save).toBeDisabled();

    await userEvent.type(screen.getByLabelText("Description"), "!");

    expect(save).toBeEnabled();
  });

  it("keeps Save disabled for a blank name", async () => {
    renderDialog();
    const name = screen.getByLabelText("Name");

    await userEvent.clear(name);
    await userEvent.type(name, "   ");

    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("saves the trimmed name, hands back the result and closes", async () => {
    const updated = { ...PLAYLIST, name: "Night Drive" };
    updatePlaylistDetails.mockResolvedValue(updated);
    const { onClose, onSaved } = renderDialog();
    const name = screen.getByLabelText("Name");

    await userEvent.clear(name);
    await userEvent.type(name, "  Night Drive ");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(updatePlaylistDetails).toHaveBeenCalledWith("pl1", {
      name: "Night Drive",
      description: "Long drives",
    });
    expect(onSaved).toHaveBeenCalledWith(updated);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("locks both buttons while the save is in flight", async () => {
    let finish: (p: Playlist) => void = () => {};
    updatePlaylistDetails.mockReturnValue(
      new Promise<Playlist>((resolve) => {
        finish = resolve;
      }),
    );
    const { onClose } = renderDialog();

    await userEvent.type(screen.getByLabelText("Name"), " II");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeDisabled();

    finish({ ...PLAYLIST, name: "Road Trip II" });

    await vi.waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(updatePlaylistDetails).toHaveBeenCalledTimes(1);
  });

  it("shows an error and stays open when the save fails", async () => {
    updatePlaylistDetails.mockRejectedValue(new Error("boom"));
    const { onClose, onSaved } = renderDialog();

    await userEvent.type(screen.getByLabelText("Name"), " II");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(
      await screen.findByText("Failed to save. Try again."),
    ).toBeInTheDocument();
    expect(onSaved).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    // The form is usable again, so the user can retry.
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
  });

  it("closes on Cancel without saving", async () => {
    const { onClose } = renderDialog();

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(updatePlaylistDetails).not.toHaveBeenCalled();
  });

  it("closes on Escape", async () => {
    const { onClose } = renderDialog();

    await userEvent.keyboard("{Escape}");

    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
