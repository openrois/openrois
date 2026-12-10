import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RoISClient } from "@openrois/sdk";
import mockProfile from "./mock-profile.json";
import { Session, connectedWithoutToken, lastUrl, mayNeedToken } from "../lib/session";
import { connectSnippet } from "../lib/snippets";

vi.mock("@openrois/sdk", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@openrois/sdk")>();
  return { ...actual, RoISClient: { connect: vi.fn() } };
});

const connect = vi.mocked(RoISClient.connect);
const TOKEN = "s3cret-token";

/** A client that answers get_profile and nothing else, which is all connect() needs. */
function fakeClient(): RoISClient {
  return {
    on: vi.fn(),
    off: vi.fn(),
    getProfile: vi.fn(async () => mockProfile),
    disconnect: vi.fn(async () => undefined),
  } as unknown as RoISClient;
}

/** A Storage that keeps its items in a Map the test can read. */
function memoryStorage(items: Map<string, string>): Storage {
  return {
    get length() {
      return items.size;
    },
    key: (index: number) => [...items.keys()][index] ?? null,
    getItem: (key: string) => items.get(key) ?? null,
    setItem: (key: string, value: string) => void items.set(key, String(value)),
    removeItem: (key: string) => void items.delete(key),
    clear: () => items.clear(),
  };
}

let local: Map<string, string>;
let sessionItems: Map<string, string>;

beforeEach(() => {
  local = new Map();
  sessionItems = new Map();
  vi.stubGlobal("localStorage", memoryStorage(local));
  vi.stubGlobal("sessionStorage", memoryStorage(sessionItems));
  connect.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a token", () => {
  it("goes to the SDK's token option, and nowhere else", async () => {
    connect.mockResolvedValue(fakeClient());
    const session = new Session();

    await session.connect("ws://gateway:8765", { token: TOKEN, connectTimeout: 2000 });

    expect(connect).toHaveBeenCalledWith(
      "ws://gateway:8765",
      expect.objectContaining({ token: TOKEN, transport: expect.objectContaining({ connectTimeout: 2000 }) }),
    );
    const state = session.snapshot();
    expect(state.status).toBe("connected");
    expect(state.withToken).toBe(true);
    expect(JSON.stringify(state)).not.toContain(TOKEN);
    expect([...local.values(), ...sessionItems.values()].join(" ")).not.toContain(TOKEN);
    expect(local.get("openrois-inspector-url")).toBe("ws://gateway:8765");
  });

  it("goes again with a reconnect, from memory", async () => {
    connect.mockResolvedValue(fakeClient());
    const session = new Session();
    await session.connect("ws://gateway:8765", { token: TOKEN });

    await session.reconnect();

    expect(connect).toHaveBeenCalledTimes(2);
    expect(connect.mock.calls[1][0]).toBe("ws://gateway:8765");
    expect(connect.mock.calls[1][1]).toMatchObject({ token: TOKEN });
  });

  it("is not in the connect snippet, only the option is", () => {
    expect(connectSnippet("ws://gateway:8765", true)).toContain('RoISClient.connect("ws://gateway:8765", { token })');
    expect(connectSnippet("ws://gateway:8765")).toContain('RoISClient.connect("ws://gateway:8765");');
  });
});

describe("a failed connect", () => {
  it("says the gateway may require a token when none was given", async () => {
    connect.mockRejectedValue(new Error("WebSocket connection failed: unknown error"));
    const session = new Session();

    await session.connect("ws://gateway:8765", { token: "" });

    expect(session.snapshot().status).toBe("error");
    expect(mayNeedToken(session.snapshot())).toBe(true);
  });

  it.each([
    ["the token field", "ws://gateway:8765", TOKEN],
    ["the URL", "ws://gateway:8765/?token=abc", ""],
  ])("does not, with a token from %s", async (_name, url, token) => {
    connect.mockRejectedValue(new Error("WebSocket connection failed: unknown error"));
    const session = new Session();

    await session.connect(url, { token });

    expect(session.snapshot().status).toBe("error");
    expect(mayNeedToken(session.snapshot())).toBe(false);
  });

  it("saves nothing", async () => {
    connect.mockRejectedValue(new Error("WebSocket connection failed: unknown error"));
    const session = new Session();

    await session.connect("ws://gateway:8765", { token: TOKEN });

    expect(local.size + sessionItems.size).toBe(0);
  });
});

describe("a token in the URL", () => {
  it("moves to the token option, and the URL is shown and saved without it", async () => {
    connect.mockResolvedValue(fakeClient());
    const session = new Session();

    await session.connect(`ws://gateway:8765/?a=1&token=${TOKEN}`);

    expect(connect).toHaveBeenCalledWith("ws://gateway:8765/?a=1", expect.objectContaining({ token: TOKEN }));
    const state = session.snapshot();
    expect(state.status).toBe("connected");
    expect(state.url).toBe("ws://gateway:8765/?a=1");
    expect(state.withToken).toBe(true);
    expect(JSON.stringify(state)).not.toContain(TOKEN);
    expect([...local.values(), ...sessionItems.values()].join(" ")).not.toContain(TOKEN);
  });

  it("gives way to the token field", async () => {
    connect.mockResolvedValue(fakeClient());
    await new Session().connect("ws://gateway:8765/?token=from-url", { token: TOKEN });
    expect(connect).toHaveBeenCalledWith("ws://gateway:8765/", expect.objectContaining({ token: TOKEN }));
  });

  it("is dropped from a URL an earlier version saved", () => {
    local.set("openrois-inspector-url", `ws://gateway:8765/?token=${TOKEN}`);
    expect(lastUrl()).toBe("ws://gateway:8765/");
  });
});

describe("the No token note", () => {
  it("shows for a session the gateway accepted without a token", async () => {
    connect.mockResolvedValue(fakeClient());
    const session = new Session();
    await session.connect("ws://gateway:8765");
    expect(connectedWithoutToken(session.snapshot())).toBe(true);

    await session.connect("ws://gateway:8765", { token: TOKEN });
    expect(connectedWithoutToken(session.snapshot())).toBe(false);
  });
});
