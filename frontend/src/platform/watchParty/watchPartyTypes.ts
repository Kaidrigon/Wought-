import type { MediaIdentity } from "../engine/engineTypes.ts";

/**
 * Watch Party WebSocket Protocol v1 — CONTRACT & PURE HELPERS ONLY.
 *
 * Implementation belongs to Phase 3 (after Phase 1 architecture & Phase 2 redesign).
 *
 * Core invariants:
 * - Zero cloud video relaying: every participant resolves & plays independently.
 * - Host-only playback control (`PLAY`, `PAUSE`, `SEEK`, `SET_MEDIA`, `END_ROOM`).
 * - Participants may chat, react, and send action requests (host approves/ignores).
 * - Authenticate WebSocket via short-lived ticket, never raw JWT in URL query string.
 */

export const WATCH_PARTY_PROTOCOL_VERSION = 1 as const;
export type WatchPartyProtocolVersion = typeof WATCH_PARTY_PROTOCOL_VERSION;

export type WatchPartyRole = "host" | "participant";
export type WatchPartyPlaybackState = "idle" | "paused" | "playing" | "ended";
export type ParticipantResolveStatus =
    | "loading"
    | "ready"
    | "unsupported"
    | "failed";

export type WatchPartyErrorCode =
    | "invalid_message"
    | "incompatible_version"
    | "unauthorized"
    | "forbidden_not_host"
    | "room_not_found"
    | "room_ended"
    | "rate_limited"
    | "internal";

export type WatchPartyParticipant = {
    participantId: string;
    displayName: string;
    role: WatchPartyRole;
    resolveStatus: ParticipantResolveStatus;
    connected: boolean;
};

export type WatchPartyCheckpoint = {
    seq: number;
    state: WatchPartyPlaybackState;
    identity: MediaIdentity | null;
    mediaTimeSec: number;
    playbackRate: number;
    /** Authoritative server epoch ms corresponding to `mediaTimeSec`. */
    serverAnchorMs: number;
};

export type ParticipantActionRequest = {
    requestId: string;
    fromParticipantId: string;
    action: "pause" | "play" | "seek" | "change_episode";
    targetTimeSec?: number;
    note?: string;
};

type EnvelopeBase = {
    v: WatchPartyProtocolVersion;
    msgId: string;
};

export type WatchPartyClientMessage = EnvelopeBase &
    (
        | { type: "ROOM_JOIN"; roomId: string; wsTicket: string }
        | { type: "ROOM_LEAVE" }
        | { type: "HEARTBEAT"; t0: number }
        | { type: "RESOLVE_STATUS"; status: ParticipantResolveStatus; reason?: string }
        | { type: "HOST_PLAY"; mediaTimeSec: number }
        | { type: "HOST_PAUSE"; mediaTimeSec: number }
        | { type: "HOST_SEEK"; mediaTimeSec: number }
        | { type: "HOST_SET_MEDIA"; identity: MediaIdentity; startAtSec?: number }
        | { type: "HOST_END_ROOM" }
        | { type: "REQUEST_SYNC" }
        | { type: "CHAT"; text: string }
        | { type: "REACTION"; emoji: string }
        | {
            type: "ACTION_REQUEST";
            action: ParticipantActionRequest["action"];
            targetTimeSec?: number;
            note?: string;
        }
        | { type: "HOST_REQUEST_DECISION"; requestId: string; approved: boolean }
    );

export type WatchPartyServerMessage = EnvelopeBase &
    (
        | {
            type: "ROOM_SNAPSHOT";
            roomId: string;
            hostParticipantId: string;
            selfParticipantId: string;
            participants: WatchPartyParticipant[];
            checkpoint: WatchPartyCheckpoint;
        }
        | { type: "PARTICIPANT_JOINED"; participant: WatchPartyParticipant }
        | { type: "PARTICIPANT_LEFT"; participantId: string }
        | { type: "PARTICIPANT_STATUS"; participantId: string; status: ParticipantResolveStatus }
        | { type: "CHECKPOINT"; checkpoint: WatchPartyCheckpoint }
        | { type: "HEARTBEAT_ACK"; t0: number; serverNowMs: number }
        | { type: "CHAT"; participantId: string; displayName: string; text: string; sentAtUtc: string }
        | { type: "REACTION"; participantId: string; emoji: string; sentAtUtc: string }
        | { type: "ACTION_REQUEST"; request: ParticipantActionRequest }
        | { type: "ACTION_REQUEST_RESOLVED"; requestId: string; approved: boolean }
        | { type: "ROOM_ENDED"; reason: string }
        | { type: "ERROR"; code: WatchPartyErrorCode; message: string; retryable: boolean }
    );

const CLIENT_MESSAGE_TYPES = new Set<string>([
    "ROOM_JOIN",
    "ROOM_LEAVE",
    "HEARTBEAT",
    "RESOLVE_STATUS",
    "HOST_PLAY",
    "HOST_PAUSE",
    "HOST_SEEK",
    "HOST_SET_MEDIA",
    "HOST_END_ROOM",
    "REQUEST_SYNC",
    "CHAT",
    "REACTION",
    "ACTION_REQUEST",
    "HOST_REQUEST_DECISION",
]);

const SERVER_MESSAGE_TYPES = new Set<string>([
    "ROOM_SNAPSHOT",
    "PARTICIPANT_JOINED",
    "PARTICIPANT_LEFT",
    "PARTICIPANT_STATUS",
    "CHECKPOINT",
    "HEARTBEAT_ACK",
    "CHAT",
    "REACTION",
    "ACTION_REQUEST",
    "ACTION_REQUEST_RESOLVED",
    "ROOM_ENDED",
    "ERROR",
]);

export function validateWatchPartyClientMessage(
    raw: unknown
): { ok: true; message: WatchPartyClientMessage } | { ok: false; code: WatchPartyErrorCode; reason: string } {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        return { ok: false, code: "invalid_message", reason: "Message must be a JSON object." };
    }
    const obj = raw as Record<string, unknown>;
    if (obj.v !== WATCH_PARTY_PROTOCOL_VERSION) {
        return {
            ok: false,
            code: "incompatible_version",
            reason: `Expected protocol version ${WATCH_PARTY_PROTOCOL_VERSION}.`,
        };
    }
    if (typeof obj.msgId !== "string" || !obj.msgId.trim()) {
        return { ok: false, code: "invalid_message", reason: "Missing msgId." };
    }
    if (typeof obj.type !== "string" || !CLIENT_MESSAGE_TYPES.has(obj.type)) {
        return { ok: false, code: "invalid_message", reason: "Unknown client message type." };
    }
    if (obj.type === "HOST_SEEK" && (typeof obj.mediaTimeSec !== "number" || !Number.isFinite(obj.mediaTimeSec) || obj.mediaTimeSec < 0)) {
        return { ok: false, code: "invalid_message", reason: "HOST_SEEK requires non-negative finite mediaTimeSec." };
    }
    if (obj.type === "CHAT" && (typeof obj.text !== "string" || !obj.text.trim() || obj.text.length > 500)) {
        return { ok: false, code: "invalid_message", reason: "CHAT text must be 1–500 characters." };
    }
    return { ok: true, message: obj as WatchPartyClientMessage };
}

export function validateWatchPartyServerMessage(
    raw: unknown
): { ok: true; message: WatchPartyServerMessage } | { ok: false; code: WatchPartyErrorCode; reason: string } {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
        return { ok: false, code: "invalid_message", reason: "Message must be a JSON object." };
    }
    const obj = raw as Record<string, unknown>;
    if (obj.v !== WATCH_PARTY_PROTOCOL_VERSION) {
        return {
            ok: false,
            code: "incompatible_version",
            reason: `Expected protocol version ${WATCH_PARTY_PROTOCOL_VERSION}.`,
        };
    }
    if (typeof obj.msgId !== "string" || !obj.msgId.trim()) {
        return { ok: false, code: "invalid_message", reason: "Missing msgId." };
    }
    if (typeof obj.type !== "string" || !SERVER_MESSAGE_TYPES.has(obj.type)) {
        return { ok: false, code: "invalid_message", reason: "Unknown server message type." };
    }
    return { ok: true, message: obj as WatchPartyServerMessage };
}

export type ClockOffsetSample = {
    t0: number;
    t1: number;
    serverNowMs: number;
};

/** NTP-style offset estimate: `offset = serverNow - (t0 + RTT/2)`. */
export function estimateClockOffsetMs(sample: ClockOffsetSample): number {
    const rtt = Math.max(0, sample.t1 - sample.t0);
    return sample.serverNowMs - (sample.t0 + rtt / 2);
}

export type DriftCorrection =
    | { action: "none"; driftSec: number }
    | { action: "nudge_rate"; driftSec: number; targetRate: number }
    | { action: "hard_seek"; driftSec: number; targetSec: number };

/**
 * Pure drift correction helper:
 * - `|drift| < 0.5s`: ignore
 * - `0.5s <= |drift| <= 2.0s`: gentle playback rate adjustment (0.95x / 1.05x)
 * - `|drift| > 2.0s`: hard seek to target
 */
export function computeDriftCorrection(params: {
    checkpoint: WatchPartyCheckpoint;
    estimatedServerNowMs: number;
    localPositionSec: number;
}): DriftCorrection {
    const { checkpoint, estimatedServerNowMs, localPositionSec } = params;

    if (checkpoint.state !== "playing") {
        const driftSec = checkpoint.mediaTimeSec - localPositionSec;
        if (Math.abs(driftSec) > 2.0) {
            return { action: "hard_seek", driftSec, targetSec: Math.max(0, checkpoint.mediaTimeSec) };
        }
        return { action: "none", driftSec };
    }

    const elapsedSec = Math.max(0, (estimatedServerNowMs - checkpoint.serverAnchorMs) / 1000);
    const targetSec = Math.max(0, checkpoint.mediaTimeSec + elapsedSec * checkpoint.playbackRate);
    const driftSec = targetSec - localPositionSec;
    const absDrift = Math.abs(driftSec);

    if (absDrift < 0.5) {
        return { action: "none", driftSec };
    }
    if (absDrift <= 2.0) {
        return {
            action: "nudge_rate",
            driftSec,
            targetRate: driftSec > 0 ? 1.05 : 0.95,
        };
    }
    return { action: "hard_seek", driftSec, targetSec };
}
