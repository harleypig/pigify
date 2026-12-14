// @vitest-environment jsdom
import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosError, AxiosHeaders } from "axios";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Track } from "../services/api";

// TrackList loads its data through apiService and composes HeartButton, which
// also reaches for apiService.checkFavorites. Mock apiService so no request is
// made and every call resolves deterministically; the pure rateLimitMessage
// helper stays real, since the hydrate warning is built from it.
const getSortFields = vi.fn();
const listSortPresets = vi.fn();
const getAllPlaylistTracks = vi.fn();
const checkFavorites = vi.fn();
const getUndoStatus = vi.fn();
const getPlaylist = vi.fn();
const hydrateTracks = vi.fn();
vi.mock("../services/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../services/api")>();
  return {
    rateLimitMessage: actual.rateLimitMessage,
    apiService: {
      getSortFields: (...a: unknown[]) => getSortFields(...a),
      listSortPresets: (...a: unknown[]) => listSortPresets(...a),
      getAllPlaylistTracks: (...a: unknown[]) => getAllPlaylistTracks(...a),
      checkFavorites: (...a: unknown[]) => checkFavorites(...a),
      getUndoStatus: (...a: unknown[]) => getUndoStatus(...a),
      getPlaylist: (...a: unknown[]) => getPlaylist(...a),
      hydrateTracks: (...a: unknown[]) => hydrateTracks(...a),
    },
  };
});

import TrackList from "./TrackList";

const track = (over: Partial<Track> = {}): Track => ({
  id: "id1",
  name: "Song One",
  artists: ["Artist One"],
  album: "Album One",
  duration_ms: 200000,
  uri: "spotify:track:id1",
  image_url: "http://img/one.jpg",
  explicit: false,
  ...over,
});

const TRACKS: Track[] = [
  track(),
  track({
    id: "id2",
    name: "Song Two",
    artists: ["Artist Two"],
    album: "Album Two",
    uri: "spotify:track:id2",
    image_url: "",
  }),
];

describe("TrackList", () => {
  beforeEach(() => {
    // Column visibility persists to localStorage; clear it so each test
    // starts from the default (all columns shown).
    localStorage.clear();
    // Sort metadata is loaded once on mount; keep it empty so no hydration or
    // sorting transforms run (the rows render in load order).
    getSortFields.mockResolvedValue({ fields: [] });
    listSortPresets.mockResolvedValue([]);
    getUndoStatus.mockResolvedValue({ available: false, applied_at: null });
    getPlaylist.mockResolvedValue({
      id: "pl1",
      name: "My Playlist",
      description: "",
      images: [],
    });
    // Loved state per track — supplied so HeartButton does not fetch again.
    checkFavorites.mockResolvedValue([
      { sources: { spotify: false, lastfm: null } },
      { sources: { spotify: false, lastfm: null } },
    ]);
  });

  it("shows the loading state before tracks resolve", () => {
    // Never-resolving promise keeps the component in its initial loading state.
    getAllPlaylistTracks.mockReturnValue(new Promise(() => {}));

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    // "Loading <playlist> …" — the playlist name may not have resolved yet.
    expect(screen.getByText(/Loading .+/)).toBeInTheDocument();
  });

  it("renders a row per track from the loaded data", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    expect(await screen.findByText("Song One")).toBeInTheDocument();
    expect(screen.getByText("Song Two")).toBeInTheDocument();
    expect(getAllPlaylistTracks).toHaveBeenCalledWith("pl1");
    // Header track count reflects the loaded rows.
    // Count + total playtime (each fixture track is 200s → 2 tracks ≈ 7 min).
    expect(screen.getByText(/2 tracks · \d+ min/)).toBeInTheDocument();
  });

  it("shows the playlist name as the header", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    expect(
      await screen.findByRole("heading", { name: "My Playlist" }),
    ).toBeInTheDocument();
  });

  it("renders an empty track list when the playlist has no tracks", async () => {
    getAllPlaylistTracks.mockResolvedValue([]);

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    expect(await screen.findByText(/0 tracks · 0 min/)).toBeInTheDocument();
    expect(screen.queryByText("Song One")).not.toBeInTheDocument();
  });

  it("shows the error state when loading tracks fails", async () => {
    getAllPlaylistTracks.mockRejectedValue(new Error("boom"));

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    expect(
      await screen.findByText("Failed to load tracks"),
    ).toBeInTheDocument();
  });

  it("plays and focuses a track when its name is clicked", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);
    const onTrackSelect = vi.fn();
    const onTrackFocus = vi.fn();

    render(
      <TrackList
        playlistId="pl1"
        onTrackSelect={onTrackSelect}
        onTrackFocus={onTrackFocus}
      />,
    );

    const name = await screen.findByRole("button", { name: "Song One" });
    await userEvent.click(name);

    expect(onTrackSelect).toHaveBeenCalledWith("spotify:track:id1");
    expect(onTrackFocus).toHaveBeenCalledWith("id1");
  });

  it("selects a row on a plain body click without playing", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);
    const onTrackSelect = vi.fn();

    render(<TrackList playlistId="pl1" onTrackSelect={onTrackSelect} />);

    // Click the artists cell (row body, not the name button) — this should
    // select the row, not start playback.
    const row = (await screen.findByText("Artist One")).closest(".track-item");
    await userEvent.click(row as Element);

    expect(row).toHaveClass("selected");
    expect(onTrackSelect).not.toHaveBeenCalled();
  });

  it("unhighlights a row when its highlighted body is clicked again", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    const row = (await screen.findByText("Artist One")).closest(".track-item");
    await userEvent.click(row as Element);
    expect(row).toHaveClass("selected");

    // Clicking the highlighted row again clears its highlight.
    await userEvent.click(row as Element);
    expect(row).not.toHaveClass("selected");
  });

  it("hides a column's cells when toggled off in the chooser", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);

    render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);

    // Album cells are shown by default.
    expect(await screen.findByText("Album One")).toBeInTheDocument();

    // Toggle the Album column off via the chooser checkbox.
    await userEvent.click(screen.getByRole("checkbox", { name: "Album" }));

    expect(screen.queryByText("Album One")).not.toBeInTheDocument();
    expect(screen.queryByText("Album Two")).not.toBeInTheDocument();
  });

  it("opens the track info panel on right-click of the name", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);
    const onTrackSelect = vi.fn();
    const onTrackFocus = vi.fn();

    render(
      <TrackList
        playlistId="pl1"
        onTrackSelect={onTrackSelect}
        onTrackFocus={onTrackFocus}
      />,
    );

    const name = await screen.findByRole("button", { name: "Song One" });
    fireEvent.contextMenu(name);

    expect(onTrackFocus).toHaveBeenCalledWith("id1");
    expect(onTrackSelect).not.toHaveBeenCalled();
  });

  it("opens the track info panel from the per-row info button without playing", async () => {
    getAllPlaylistTracks.mockResolvedValue(TRACKS);
    const onTrackSelect = vi.fn();
    const onTrackFocus = vi.fn();

    render(
      <TrackList
        playlistId="pl1"
        onTrackSelect={onTrackSelect}
        onTrackFocus={onTrackFocus}
      />,
    );

    await screen.findByRole("button", { name: "Song One" });
    await userEvent.click(
      screen.getByRole("button", { name: "Show info for Song One" }),
    );

    expect(onTrackFocus).toHaveBeenCalledWith("id1");
    expect(onTrackSelect).not.toHaveBeenCalled();
  });

  describe("hydrate failures", () => {
    // The default sort key (added_at) is declared Last.fm-backed here so the
    // first render needs hydration, without driving the sort editor.
    beforeEach(() => {
      getSortFields.mockResolvedValue({
        fields: [
          {
            key: "added_at",
            label: "Date added",
            type: "date",
            source: "lastfm",
            requires_hydration: true,
            group: "Basic",
            default: true,
          },
        ],
      });
      getAllPlaylistTracks.mockResolvedValue(TRACKS);
    });

    function httpError(
      status: number,
      data: unknown,
      headers: Record<string, string> = {},
    ): AxiosError {
      const config = { headers: new AxiosHeaders() };
      return new AxiosError("Request failed", "ERR_BAD_REQUEST", config, null, {
        status,
        statusText: "",
        data,
        headers,
        config,
      });
    }

    // The warning shows in the open menu and under the heading, so the menu
    // tests read it from the menu's own dialog.
    async function openSortMenu(): Promise<ReturnType<typeof within>> {
      await screen.findByRole("button", { name: "Song One" });
      await userEvent.click(screen.getByTitle("Sort tracks"));
      return within(screen.getByRole("dialog"));
    }

    it("shows the server's message when hydrate is rate limited", async () => {
      hydrateTracks.mockRejectedValue(
        httpError(
          429,
          { detail: "Too many requests; try again in 30 seconds." },
          { "retry-after": "30" },
        ),
      );

      render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);
      const menu = await openSortMenu();

      expect(
        await menu.findByText(
          /Failed to fetch extra data for sort: Too many requests; try again in 30 seconds\./,
        ),
      ).toBeInTheDocument();
    });

    it("gives a plain retry hint for a 429 with no Retry-After", async () => {
      hydrateTracks.mockRejectedValue(httpError(429, {}));

      render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);
      const menu = await openSortMenu();

      expect(
        await menu.findByText(
          /Failed to fetch extra data for sort: Too many requests\. Try again in a moment\./,
        ),
      ).toBeInTheDocument();
    });

    it("keeps the generic warning for a failure that is not a 429", async () => {
      hydrateTracks.mockRejectedValue(httpError(500, { detail: "boom" }));

      render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);
      const menu = await openSortMenu();

      const warning = await menu.findByText(
        /Failed to fetch extra data for sort/,
      );
      expect(warning).toHaveTextContent(
        /^⚠ Failed to fetch extra data for sort$/,
      );
    });

    it("keeps the warning in view with the sort menu closed", async () => {
      let fail: (e: unknown) => void = () => {};
      hydrateTracks.mockReturnValue(
        new Promise((_, reject) => {
          fail = reject;
        }),
      );

      render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);
      await vi.waitFor(() => expect(hydrateTracks).toHaveBeenCalled());

      // The live region is in place, empty, before the warning arrives, so
      // a screen reader announces the change rather than missing a region
      // that appeared with its text already in it.
      const status = screen.getByRole("status");
      expect(status).toBeEmptyDOMElement();

      fail(
        httpError(
          429,
          { detail: "Too many requests; try again in 30 seconds." },
          { "retry-after": "30" },
        ),
      );

      await vi.waitFor(() =>
        expect(status).toHaveTextContent(
          "⚠ Failed to fetch extra data for sort: Too many requests; try again in 30 seconds.",
        ),
      );
      expect(screen.getByRole("status")).toBe(status);
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });

    it("shows no warning when hydrate succeeds without one", async () => {
      hydrateTracks.mockResolvedValue({
        audio_features: {},
        lastfm: {},
        warnings: [],
      });

      render(<TrackList playlistId="pl1" onTrackSelect={vi.fn()} />);
      await screen.findByRole("button", { name: "Song One" });
      await vi.waitFor(() => expect(hydrateTracks).toHaveBeenCalled());
      // The tag clears in the hydrate's finally, after warnings are set.
      await vi.waitFor(() =>
        expect(screen.queryByText(/loading sort data/)).not.toBeInTheDocument(),
      );

      expect(screen.getByRole("status")).toBeEmptyDOMElement();
    });
  });
});
