
import {
    useEffect,
    useMemo,
    useRef,
    useState,
} from "react";

import {
    useNavigate,
    useParams,
    useSearchParams,
} from "react-router-dom";

import {
    ArrowLeft,
    ChevronLeft,
    ChevronRight,
    Languages,
} from "lucide-react";

import AnimeVideoPlayer from "../components/player/AnimeVideoPlayer";
import AnyFilmHlsPlayer from "../components/player/AnyFilmHlsPlayer";
import AnyFilmMp4Player from "../components/player/AnyFilmMp4Player";

import {
    isAnyFilmAniFamEnabled,
    isAnyFilmCastleEnabled,
    isAnyFilmMovieBoxEnabled,
    resolveAniFamEpisode,
    resolveCastleAnimeEpisode,
    resolveMovieBoxAnimeEpisode,
    type AnyFilmPlaybackEvent,
    type AnyFilmResolvedEpisode,
} from "../services/integrations/anyfilm";

import {
    buildAnivexaPlaybackPlan,
    fetchAnivexaProviderEpisodes,
    fetchAnivexaProviders,
    fetchAnivexaWatch,
    getRememberedAnivexaProvider,
    isAnivexaEnabled,
    rememberAnivexaProvider,
    type AnivexaEpisode,
    type AnivexaPlaybackPlan,
    type AnivexaProviderInfo,
    type AnivexaSingleProviderEpisodesResponse,
} from "../services/integrations/anivexa";

import {
    buildAnimePlayerUrl,
    clearAnimePlayerRequest,
} from "../services/player/animePlayerManager";

import type {
    AnimePlayerEvent,
    AnimePlayerLanguage,
    AnimePlayerProviderId,
} from "../services/player/animeTypes";

type WatchProviderId = AnimePlayerProviderId | "anifam" | "castle" | "moviebox" | "anivexa";

import { apiFetch } from "../services/api/api";

import "./AnimeWatchPage.css";

/*
=================================================
PROVIDER CONFIGURATION
=================================================
*/

const MEGAPLAY_BASE_URL =
    import.meta.env.VITE_MEGAPLAY_BASE_URL ||
    "https://megaplay.buzz";

const FRAMEXTV_BASE_URL =
    import.meta.env.VITE_ANIME_FRAMEXTV_BASE_URL ||
    "https://framextv.tech";

const VIDNEST_BASE_URL =
    import.meta.env.VITE_VIDNEST_BASE_URL ||
    "https://vidnest.fun";

const VIDLY_BASE_URL =
    import.meta.env.VITE_VIDLY_BASE_URL ||
    "https://vidly.fun";

/*
=================================================
ANIME PROGRESS TYPES
=================================================
*/

type AnimeProgressRecord = {
    media_id: string;
    media_type: "tv";
    media_source: "anime";
    title: string;
    poster: string | null;
    current_time: number;
    duration: number;
    episode: number;
    season: number;
    updated_at?: string | number | null;
};

type LocalAnimeProgress = AnimeProgressRecord & {
    saved_at: number;
};

const ANIME_PROGRESS_STORAGE_KEY = "wought_anime_progress";

const PROGRESS_SAVE_INTERVAL = 15_000;

/*
=================================================
LOCAL STORAGE HELPERS
=================================================
*/

function getLocalAnimeProgress(): LocalAnimeProgress[] {
    try {
        const stored = localStorage.getItem(
            ANIME_PROGRESS_STORAGE_KEY
        );

        if (!stored) return [];

        const parsed = JSON.parse(stored);

        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return [];
    }
}

function saveLocalAnimeProgress(
    progress: LocalAnimeProgress
) {
    try {
        const existing = getLocalAnimeProgress();

        const updated = existing.filter(
            (item) => item.media_id !== progress.media_id
        );

        updated.unshift(progress);

        localStorage.setItem(
            ANIME_PROGRESS_STORAGE_KEY,
            JSON.stringify(updated.slice(0, 50))
        );
    } catch (error) {
        console.warn(
            "Unable to save local anime progress:",
            error
        );
    }
}

/*
=================================================
ANIME WATCH PAGE
=================================================
*/

export default function AnimeWatchPage() {
    const navigate = useNavigate();

    const { id } = useParams<{ id: string }>();

    const [
        searchParams,
        setSearchParams,
    ] = useSearchParams();

    /*
    =================================================
    ANIME ID
    =================================================
    */

    const animeId = Number(id);

    const validAnimeId = useMemo(() => {
        return (
            Number.isInteger(animeId) &&
            animeId > 0
        );
    }, [animeId]);

    const mediaId = String(animeId);

    /*
    =================================================
    EPISODE
    =================================================
    */

    const hasExplicitEpisode =
        searchParams.has("episode");

    const episodeParam = Number(
        searchParams.get("episode") ?? "1"
    );

    const episode =
        Number.isInteger(episodeParam) &&
        episodeParam > 0
            ? episodeParam
            : 1;

    /*
    =================================================
    SEASON
    =================================================
    */

    const seasonParam = Number(
        searchParams.get("season") ?? "1"
    );

    const season =
        Number.isInteger(seasonParam) &&
        seasonParam > 0
            ? seasonParam
            : 1;

    /*
    =================================================
    LANGUAGE
    =================================================
    */

    const languageParam =
        searchParams.get("lang");

    const language: AnimePlayerLanguage =
        languageParam === "dub"
            ? "dub"
            : "sub";

    /*
    =================================================
    PROVIDER
    =================================================
    */

    const anifamEnabled = isAnyFilmAniFamEnabled();
    const castleEnabled = isAnyFilmCastleEnabled();
    const movieboxEnabled = isAnyFilmMovieBoxEnabled();
    const anivexaEnabled = isAnivexaEnabled();

    const [
        selectedProviderId,
        setSelectedProviderId,
    ] = useState<WatchProviderId>(
        "megaplay"
    );

    const [
        anivexaProviders,
        setAnivexaProviders,
    ] = useState<AnivexaProviderInfo[]>([]);

    const [
        anivexaEpisodesByProvider,
        setAnivexaEpisodesByProvider,
    ] = useState<Record<string, AnivexaSingleProviderEpisodesResponse>>({});

    const [
        selectedAnivexaProvider,
        setSelectedAnivexaProvider,
    ] = useState<string | null>(() => getRememberedAnivexaProvider());

    const [
        anivexaEpisodesLoading,
        setAnivexaEpisodesLoading,
    ] = useState(false);

    const [
        anivexaEpisodesError,
        setAnivexaEpisodesError,
    ] = useState<string | null>(null);

    const [
        anivexaPlan,
        setAnivexaPlan,
    ] = useState<AnivexaPlaybackPlan | null>(null);

    const [
        anivexaWatchLoading,
        setAnivexaWatchLoading,
    ] = useState(false);

    const [
        anivexaWatchError,
        setAnivexaWatchError,
    ] = useState<string | null>(null);

    const [
        anivexaRetryToken,
        setAnivexaRetryToken,
    ] = useState(0);

    const activeAnivexaEpisodesKey = selectedAnivexaProvider
        ? `${animeId}:${selectedAnivexaProvider}`
        : null;

    const activeAnivexaProviderEntry = activeAnivexaEpisodesKey
        ? anivexaEpisodesByProvider[activeAnivexaEpisodesKey] ?? null
        : null;

    const activeAnivexaEpisodes: AnivexaEpisode[] = useMemo(() => {
        if (!activeAnivexaProviderEntry) return [];
        const list =
            language === "dub"
                ? activeAnivexaProviderEntry.dub
                : activeAnivexaProviderEntry.sub;
        if (list.length > 0) return list;
        return activeAnivexaProviderEntry.sub;
    }, [activeAnivexaProviderEntry, language]);

    const [
        anifamResolved,
        setAnifamResolved,
    ] = useState<AnyFilmResolvedEpisode | null>(null);

    const [
        anifamLoading,
        setAnifamLoading,
    ] = useState(false);

    const [
        anifamError,
        setAnifamError,
    ] = useState<string | null>(null);

    const [
        anifamRetryToken,
        setAnifamRetryToken,
    ] = useState(0);

    /*
    =================================================
    PLAYER
    =================================================
    */

    const [
        player,
        setPlayer,
    ] = useState<{
        url: string;
        title: string;
    } | null>(null);

    const [
        error,
        setError,
    ] = useState<string | null>(null);

    /*
    =================================================
    PROGRESS STATE
    =================================================
    */

    const [
        progressReady,
        setProgressReady,
    ] = useState(false);

    const [
        resumeAt,
        setResumeAt,
    ] = useState(0);

    const lastKnownTimeRef = useRef(0);

    const lastKnownDurationRef = useRef(0);

    const lastProgressSaveRef = useRef(0);

    const completionHandledRef = useRef(false);

    /*
    =================================================
    RESTORE ANIME PROGRESS
    =================================================

    Logged-in users:
        Restore from the anime-only backend records.

    Guests:
        Restore from the anime-only localStorage key.

    If the user opened the normal anime detail page,
    restore the saved episode automatically.

    If the URL already contains an episode, respect
    that episode and restore its position only when
    it matches the saved episode.
    */

    useEffect(() => {
        let cancelled = false;

        async function restoreProgress() {
            setProgressReady(false);

            setResumeAt(0);

            lastKnownTimeRef.current = 0;
            lastKnownDurationRef.current = 0;

            if (!validAnimeId) {
                setProgressReady(true);
                return;
            }

            const token = localStorage.getItem("token");

            let savedProgress: AnimeProgressRecord | null = null;

            if (token) {
                try {
                    const response = await apiFetch(
                        "/progress?media_source=anime"
                    );

                    if (response.ok) {
                        const data = await response.json();

                        if (Array.isArray(data)) {
                            savedProgress =
                                data.find(
                                    (item: AnimeProgressRecord) =>
                                        String(item.media_id) === mediaId
                                ) ?? null;
                        }
                    }
                } catch (error) {
                    console.warn(
                        "Unable to restore anime progress from the server:",
                        error
                    );
                }
            } else {
                const localProgress =
                    getLocalAnimeProgress();

                savedProgress =
                    localProgress.find(
                        (item) => item.media_id === mediaId
                    ) ?? null;
            }

            if (cancelled) return;

            if (savedProgress) {
                const savedEpisode =
                    Number(savedProgress.episode) || 1;

                const savedSeason =
                    Number(savedProgress.season) || 1;

                const savedTime =
                    Math.max(
                        0,
                        Number(savedProgress.current_time) || 0
                    );

                const shouldRestoreEpisode =
                    !hasExplicitEpisode;

                const shouldRestorePosition =
                    shouldRestoreEpisode ||
                    savedEpisode === episode;

                if (shouldRestoreEpisode) {
                    setSearchParams({
                        episode: String(savedEpisode),
                        lang: language,
                        ...(savedSeason > 1
                            ? {
                                season: String(savedSeason),
                            }
                            : {}),
                    });
                }

                if (shouldRestorePosition) {
                    lastKnownTimeRef.current = savedTime;

                    lastKnownDurationRef.current =
                        Number(savedProgress.duration) || 0;

                    setResumeAt(savedTime);
                }
            }

            setProgressReady(true);
        }

        restoreProgress();

        return () => {
            cancelled = true;
        };
    }, [
        animeId,
        mediaId,
        validAnimeId,
    ]);

    /*
    =================================================
    SAVE ANIME PROGRESS
    =================================================

    The media_source field is always "anime".

    This prevents AniList IDs from colliding with
    TMDB IDs in cinema progress records.
    */

    async function saveAnimeProgress(
        currentTime: number,
        duration: number,
        completed = false
    ) {
        if (!validAnimeId) return;

        const safeCurrentTime = Math.max(
            0,
            Math.floor(currentTime)
        );

        const safeDuration = Math.max(
            0,
            Math.floor(duration)
        );

        if (
            !completed &&
            safeDuration > 0 &&
            safeCurrentTime / safeDuration < 0.05
        ) {
            return;
        }
    console.log("[ANIME PROGRESS] Saving locally...");
        const progressRecord: LocalAnimeProgress = {
            media_id: mediaId,
            media_type: "tv",
            media_source: "anime",
            title: `Anime ${animeId}`,
            poster: null,
            current_time: safeCurrentTime,
            duration: safeDuration,
            episode,
            season,
            saved_at: Date.now(),
        };

        if (completed) {
            /*
            The completed episode is advancing.
            Keep the next episode as the local
            continue-watching position.
            */

            saveLocalAnimeProgress({
                ...progressRecord,
                episode: episode + 1,
                current_time: 0,
                duration: 0,
            });

            lastKnownTimeRef.current = 0;
            lastKnownDurationRef.current = 0;
        } else {
            saveLocalAnimeProgress(progressRecord);
        }

        const token = localStorage.getItem("token");

        if (!token) return;

        try {
            const response = await apiFetch(
                "/progress",
                {
                    method: "POST",
                    headers: {
                        "Content-Type": "application/json",
                    },
                    body: JSON.stringify({
                        media_id: mediaId,
                        media_type: "tv",
                        media_source: "anime",
                        title: `Anime ${animeId}`,
                        poster: null,
                        current_time: safeCurrentTime,
                        duration: safeDuration,
                        episode,
                        season,
                        completed,
                    }),
                }
            );

            if (!response.ok) {
                console.warn(
                    "The server did not save anime progress."
                );
            }
        } catch (error) {
            console.warn(
                "Unable to save anime progress:",
                error
            );
        }
    }

    /*
    =================================================
    BUILD PLAYER
    =================================================
    */

    useEffect(() => {
        if (!progressReady) return;

        if (!validAnimeId) {
            setPlayer(null);
            setAnifamResolved(null);
            setAnifamLoading(false);
            setAnifamError(null);

            setError("That anime ID is not valid.");

            return;
        }

        setError(null);

        if (selectedProviderId === "anivexa") {
            if (!anivexaEnabled) {
                setSelectedProviderId("megaplay");
                return;
            }
            clearAnimePlayerRequest();
            setPlayer(null);
            setAnifamResolved(null);
            setAnifamError(null);
            setAnifamLoading(false);
            return;
        }

        if (
            selectedProviderId === "anifam" ||
            selectedProviderId === "castle" ||
            selectedProviderId === "moviebox"
        ) {
            const isCastle = selectedProviderId === "castle";
            const isMovieBox = selectedProviderId === "moviebox";
            if (
                (isCastle && !castleEnabled) ||
                (isMovieBox && !movieboxEnabled) ||
                (!isCastle && !isMovieBox && !anifamEnabled)
            ) {
                setSelectedProviderId("megaplay");
                return;
            }

            clearAnimePlayerRequest();
            setPlayer(null);

            const controller = new AbortController();
            setAnifamResolved(null);
            setAnifamError(null);
            setAnifamLoading(true);

            const resolverPromise = isMovieBox
                ? resolveMovieBoxAnimeEpisode({
                    anilistId: animeId,
                    season,
                    episode,
                    signal: controller.signal,
                })
                : isCastle
                    ? resolveCastleAnimeEpisode({
                        anilistId: animeId,
                        season,
                        episode,
                        language,
                        signal: controller.signal,
                    })
                    : resolveAniFamEpisode({
                        anilistId: animeId,
                        episode,
                        language,
                        signal: controller.signal,
                    });

            resolverPromise
                .then((resolved) => {
                    if (controller.signal.aborted) return;
                    setAnifamResolved(resolved);
                    setAnifamLoading(false);
                })
                .catch((err: unknown) => {
                    if (controller.signal.aborted) return;
                    const label = isMovieBox
                        ? "MovieBox"
                        : isCastle
                            ? "Castle"
                            : "AniFam";
                    const message =
                        err instanceof Error && err.message
                            ? err.message
                            : `${label} declined to cooperate.`;
                    setAnifamError(message);
                    setAnifamLoading(false);
                });

            return () => {
                controller.abort();
            };
        }

        setAnifamResolved(null);
        setAnifamError(null);
        setAnifamLoading(false);

        const result = buildAnimePlayerUrl(
            {
                anilistId: animeId,
                season,
                episode,
                language,
                autoplay: true,
                startAt: resumeAt > 0
                    ? resumeAt
                    : null,
            },
            selectedProviderId,
            {
                baseUrl: MEGAPLAY_BASE_URL,

                providerBaseUrls: {
                    megaplay: MEGAPLAY_BASE_URL,
                    framextv: FRAMEXTV_BASE_URL,
                    "vidnest-anime": VIDNEST_BASE_URL,
                    "vidnest-animepahe": VIDNEST_BASE_URL,
                    "vidly-anime": VIDLY_BASE_URL,
                },

                language,
                autoplay: true,
            }
        );

        if (!result) {
            setPlayer(null);

            setError(
                `Wought+ couldn't build ${selectedProviderId} for this episode.`
            );

            return;
        }

        setPlayer({
            url: result.url,
            title: `Episode ${episode}`,
        });

        return () => {
            clearAnimePlayerRequest();
        };
    }, [
        animeId,
        episode,
        season,
        language,
        selectedProviderId,
        validAnimeId,
        progressReady,
        resumeAt,
        anifamEnabled,
        castleEnabled,
        movieboxEnabled,
        anivexaEnabled,
        anifamRetryToken,
    ]);

    /*
    =================================================
    ANIVEXA PROVIDER DISCOVERY, EPISODES & STREAM
    =================================================
    */

    useEffect(() => {
        if (!anivexaEnabled || selectedProviderId !== "anivexa") {
            return;
        }

        const controller = new AbortController();

        async function loadProviders() {
            setAnivexaEpisodesError(null);
            try {
                const response = await fetchAnivexaProviders(controller.signal);
                if (controller.signal.aborted) return;
                if (!response.enabled || response.providers.length === 0) {
                    setAnivexaProviders([]);
                    setAnivexaEpisodesError(
                        "Anivexa is currently disabled or has no providers enabled."
                    );
                    return;
                }
                setAnivexaProviders(response.providers);
                const preferredOrder = [
                    "anizone",
                    "anikoto",
                    "anihq",
                    "animegg",
                    "kaa",
                    "animeheaven",
                ];
                setSelectedAnivexaProvider((current) => {
                    if (
                        current &&
                        response.providers.some(
                            (p) => p.provider === current && p.enabled && !p.cooling_down
                        )
                    ) {
                        return current;
                    }
                    const byOrder = preferredOrder.find((id) =>
                        response.providers.some(
                            (p) => p.provider === id && p.enabled && !p.cooling_down
                        )
                    );
                    const fallback =
                        response.providers.find((p) => p.enabled && !p.cooling_down)?.provider ??
                        response.providers[0].provider;
                    const chosen = byOrder ?? fallback;
                    rememberAnivexaProvider(chosen);
                    return chosen;
                });
            } catch (err: unknown) {
                if (controller.signal.aborted) return;
                setAnivexaProviders([]);
                setAnivexaEpisodesError(
                    err instanceof Error && err.message
                        ? err.message
                        : "Could not reach the Anivexa backend."
                );
            }
        }

        void loadProviders();

        return () => {
            controller.abort();
        };
    }, [anivexaEnabled, selectedProviderId, anivexaRetryToken]);

    useEffect(() => {
        if (
            !anivexaEnabled ||
            selectedProviderId !== "anivexa" ||
            !validAnimeId ||
            !selectedAnivexaProvider
        ) {
            return;
        }

        const providerId = selectedAnivexaProvider;
        const cacheKey = `${animeId}:${providerId}`;
        if (anivexaEpisodesByProvider[cacheKey]) {
            return;
        }

        const controller = new AbortController();

        async function loadProviderEpisodes() {
            setAnivexaEpisodesLoading(true);
            setAnivexaEpisodesError(null);
            setAnivexaPlan(null);
            setAnivexaWatchError(null);
            try {
                const response = await fetchAnivexaProviderEpisodes(
                    providerId,
                    animeId,
                    controller.signal
                );
                if (controller.signal.aborted) return;
                setAnivexaEpisodesByProvider((prev) => ({
                    ...prev,
                    [cacheKey]: response,
                }));
                setAnivexaEpisodesLoading(false);
            } catch (err: unknown) {
                if (controller.signal.aborted) return;
                setAnivexaEpisodesError(
                    err instanceof Error && err.message
                        ? err.message
                        : `${providerId} did not return episodes for this anime.`
                );
                setAnivexaEpisodesLoading(false);
            }
        }

        void loadProviderEpisodes();

        return () => {
            controller.abort();
        };
    }, [
        anivexaEnabled,
        selectedProviderId,
        validAnimeId,
        animeId,
        selectedAnivexaProvider,
        anivexaEpisodesByProvider,
        anivexaRetryToken,
    ]);

    useEffect(() => {
        if (
            !anivexaEnabled ||
            selectedProviderId !== "anivexa" ||
            !validAnimeId ||
            !progressReady ||
            !selectedAnivexaProvider ||
            !activeAnivexaProviderEntry
        ) {
            return;
        }

        const providerId = selectedAnivexaProvider;
        const providerEntry = activeAnivexaProviderEntry;
        const controller = new AbortController();

        async function resolveWatch() {
            const candidateList =
                language === "dub" ? providerEntry.dub : providerEntry.sub;
            if (candidateList.length === 0) {
                setAnivexaPlan(null);
                setAnivexaWatchLoading(false);
                setAnivexaWatchError(
                    `${providerId} has no ${language.toUpperCase()} episodes for this title.`
                );
                return;
            }

            const matchedEpisode = candidateList.find(
                (item) => Number(item.number) === episode
            );
            if (!matchedEpisode) {
                setAnivexaPlan(null);
                setAnivexaWatchLoading(false);
                setAnivexaWatchError(
                    `${providerId} does not have ${language.toUpperCase()} episode ${episode}.`
                );
                return;
            }

            setAnivexaPlan(null);
            setAnivexaWatchError(null);
            setAnivexaWatchLoading(true);

            try {
                const watch = await fetchAnivexaWatch({
                    provider: providerId,
                    anilistId: animeId,
                    episodeId: matchedEpisode.episode_id,
                    audio: language,
                    signal: controller.signal,
                });
                if (controller.signal.aborted) return;
                setAnivexaPlan(buildAnivexaPlaybackPlan(watch));
                setAnivexaWatchLoading(false);
            } catch (err: unknown) {
                if (controller.signal.aborted) return;
                setAnivexaWatchError(
                    err instanceof Error && err.message
                        ? err.message
                        : `Unable to resolve stream from ${providerId}.`
                );
                setAnivexaWatchLoading(false);
            }
        }

        void resolveWatch();

        return () => {
            controller.abort();
        };
    }, [
        anivexaEnabled,
        selectedProviderId,
        validAnimeId,
        progressReady,
        selectedAnivexaProvider,
        activeAnivexaProviderEntry,
        animeId,
        episode,
        language,
        anivexaRetryToken,
    ]);

    /*
    =================================================
    EPISODE
    =================================================
    */

    function changeEpisode(nextEpisode: number) {
        if (nextEpisode < 1) return;

        completionHandledRef.current = false;

        lastKnownTimeRef.current = 0;
        lastKnownDurationRef.current = 0;

        lastProgressSaveRef.current = 0;

        setResumeAt(0);

        setSearchParams({
            episode: String(nextEpisode),
            lang: language,
            ...(season > 1
                ? {
                    season: String(season),
                }
                : {}),
        });
    }

    /*
    =================================================
    LANGUAGE
    =================================================
    */

    function changeLanguage(
        nextLanguage: AnimePlayerLanguage
    ) {
        setSearchParams({
            episode: String(episode),
            lang: nextLanguage,
            ...(season > 1
                ? {
                    season: String(season),
                }
                : {}),
        });
    }

    /*
    =================================================
    PROVIDER
    =================================================
    */

    function changeProvider(
        providerId: WatchProviderId
    ) {
        if (providerId === selectedProviderId) {
            return;
        }

        /*
        Keep the last known playback position
        when switching providers.
        */

        setResumeAt(lastKnownTimeRef.current);

        setSelectedProviderId(providerId);
    }

    function selectAnivexaSubProvider(provider: string) {
        if (provider === selectedAnivexaProvider) return;
        setResumeAt(lastKnownTimeRef.current);
        setAnivexaPlan(null);
        setAnivexaWatchError(null);
        setAnivexaEpisodesError(null);
        rememberAnivexaProvider(provider);
        setSelectedAnivexaProvider(provider);
    }

    async function handleAnyFilmEvent(
        event: AnyFilmPlaybackEvent
    ) {
        if (
            event.anilistId !== animeId ||
            event.episode !== episode
        ) {
            return;
        }

        const currentTime = Math.max(
            0,
            Number(event.currentTime) || 0
        );

        const duration = Math.max(
            0,
            Number(event.duration) || 0
        );

        if (currentTime > 0) {
            lastKnownTimeRef.current = currentTime;
        }

        if (duration > 0) {
            lastKnownDurationRef.current = duration;
        }

        if (
            event.status === "timeupdate" ||
            event.status === "playing" ||
            event.status === "seeked" ||
            event.status === "paused"
        ) {
            const now = Date.now();

            const shouldSaveImmediately =
                event.status === "paused" ||
                event.status === "seeked";

            const shouldSavePeriodically =
                now - lastProgressSaveRef.current >=
                PROGRESS_SAVE_INTERVAL;

            if (
                shouldSaveImmediately ||
                shouldSavePeriodically
            ) {
                lastProgressSaveRef.current = now;

                await saveAnimeProgress(
                    currentTime,
                    duration
                );
            }
        }

        if (
            event.status === "completed" &&
            !completionHandledRef.current
        ) {
            completionHandledRef.current = true;

            await saveAnimeProgress(
                currentTime,
                duration,
                true
            );

            changeEpisode(episode + 1);
        }
    }

    /*
    =================================================
    PLAYER EVENTS
    =================================================
    */
    async function handlePlayerEvent(
        event: AnimePlayerEvent
    ) {
        console.log("[ANIME PLAYER EVENT]", event);
console.log("[EXPECTED]", {
    animeId,
    episode,
});
        if (
            event.anilistId !== animeId ||
            event.episode !== episode
        ) {
            return;
        }

        const currentTime = Math.max(
            0,
            Number(event.currentTime) || 0
        );

        const duration = Math.max(
            0,
            Number(event.duration) || 0
        );

        if (currentTime > 0) {
            lastKnownTimeRef.current = currentTime;
        }

        if (duration > 0) {
            lastKnownDurationRef.current = duration;
        }

        /*
        Save periodically during playback.

        Some providers only emit timeupdate events,
        so this is important for providers that do
        not send pause events.
        */

        if (
            event.status === "timeupdate" ||
            event.status === "playing" ||
            event.status === "seeked" ||
            event.status === "paused"
        ) {
            const now = Date.now();

            const shouldSaveImmediately =
                event.status === "paused" ||
                event.status === "seeked";

            const shouldSavePeriodically =
                now - lastProgressSaveRef.current >=
                PROGRESS_SAVE_INTERVAL;

            if (
                shouldSaveImmediately ||
                shouldSavePeriodically
            ) {
                lastProgressSaveRef.current = now;

                await saveAnimeProgress(
                    currentTime,
                    duration
                );
            }
        }

        /*
        Episode completion.

        Save the completion first, then move
        to the next episode.
        */

        if (
            event.status === "completed" &&
            !completionHandledRef.current
        ) {
            completionHandledRef.current = true;

            await saveAnimeProgress(
                currentTime,
                duration,
                true
            );

            changeEpisode(episode + 1);
        }
    }

    /*
    =================================================
    ERROR
    =================================================
    */

    if (error) {
        return (
            <div className="anime-watch-page">
                <div className="anime-watch-page__state">
                    <button
                        type="button"
                        className="anime-watch-page__back"
                        onClick={() =>
                            navigate(`/anime/anime/${animeId}`)
                        }
                    >
                        <ArrowLeft size={18} />

                        <span>Back</span>
                    </button>

                    <h1>{error}</h1>
                </div>
            </div>
        );
    }

    /*
    =================================================
    PAGE
    =================================================
    */

    return (
        <div className="anime-watch-page">
            <div className="anime-watch-page__topbar">
                <button
                    type="button"
                    className="anime-watch-page__back"
                    onClick={() =>
                        navigate(`/anime/anime/${animeId}`)
                    }
                >
                    <ArrowLeft size={18} />

                    <span>Back</span>
                </button>
            </div>

            <section className="anime-watch-page__player">
                {selectedProviderId === "anivexa" && anivexaEnabled ? (
                    anivexaPlan?.mode === "hls" ? (
                        <AnyFilmHlsPlayer
                            key={`anivexa-hls:${selectedAnivexaProvider}:${anivexaPlan.primarySource.streamUrl}`}
                            source={anivexaPlan.primarySource}
                            anilistId={animeId}
                            episode={episode}
                            title={`${selectedAnivexaProvider ?? "Anivexa"} · Episode ${episode}`}
                            startAt={resumeAt}
                            onEvent={handleAnyFilmEvent}
                            onFallbackRequested={() => changeProvider("megaplay")}
                        />
                    ) : anivexaPlan?.mode === "mp4" ? (
                        <AnyFilmMp4Player
                            key={`anivexa-mp4:${selectedAnivexaProvider}:${episode}`}
                            sources={anivexaPlan.sources}
                            initialSourceId={anivexaPlan.primarySource.sourceId}
                            anilistId={animeId}
                            episode={episode}
                            eyebrow={`EP ${String(episode).padStart(2, "0")}`}
                            title={`${selectedAnivexaProvider ?? "Anivexa"} · Episode ${episode}`}
                            startAt={resumeAt}
                            onEvent={handleAnyFilmEvent}
                            onFallbackRequested={() => changeProvider("megaplay")}
                        />
                    ) : anivexaPlan?.mode === "embed" ? (
                        <AnimeVideoPlayer
                            key={`anivexa-embed:${selectedAnivexaProvider}:${anivexaPlan.embedUrl}`}
                            url={anivexaPlan.embedUrl}
                            title={`${anivexaPlan.serverName} · Episode ${episode}`}
                            onEvent={handlePlayerEvent}
                        />
                    ) : anivexaPlan?.mode === "unsupported" ? (
                        <div className="anime-watch-page__player-state anime-watch-page__anifam-state">
                            <span className="anime-watch-page__signal">
                                STREAM // UNSUPPORTED
                            </span>
                            <p>{anivexaPlan.reason}</p>
                            <div className="anime-watch-page__anifam-actions">
                                <button
                                    type="button"
                                    onClick={() => changeProvider("megaplay")}
                                >
                                    Switch to MegaPlay
                                </button>
                            </div>
                        </div>
                    ) : anivexaEpisodesError || anivexaWatchError ? (
                        <div className="anime-watch-page__player-state anime-watch-page__anifam-state">
                            <span className="anime-watch-page__signal">
                                ANIVEXA // UNAVAILABLE
                            </span>
                            <p>{anivexaWatchError || anivexaEpisodesError}</p>
                            <div className="anime-watch-page__anifam-actions">
                                <button
                                    type="button"
                                    onClick={() => setAnivexaRetryToken((n) => n + 1)}
                                >
                                    Retry
                                </button>
                                <button
                                    type="button"
                                    onClick={() => changeProvider("megaplay")}
                                >
                                    Switch to MegaPlay
                                </button>
                            </div>
                        </div>
                    ) : (
                        <div className="anime-watch-page__player-state">
                            <span>
                                {anivexaEpisodesLoading
                                    ? "Discovering Anivexa providers and episodes..."
                                    : anivexaWatchLoading
                                        ? `Resolving ${selectedAnivexaProvider ?? "Anivexa"} stream...`
                                        : "Preparing Anivexa player..."}
                            </span>
                        </div>
                    )
                ) : (selectedProviderId === "anifam" && anifamEnabled) ||
                (selectedProviderId === "castle" && castleEnabled) ||
                (selectedProviderId === "moviebox" && movieboxEnabled) ? (
                    anifamResolved ? (
                        selectedProviderId === "moviebox" ? (
                            <AnyFilmMp4Player
                                key={`moviebox:${anifamResolved.externalId}:${anifamResolved.season ?? 0}:${anifamResolved.episode}`}
                                sources={anifamResolved.sources}
                                initialSourceId={anifamResolved.selectedSource.sourceId}
                                anilistId={animeId}
                                episode={episode}
                                eyebrow={`EP ${String(episode).padStart(2, "0")}`}
                                title={`${anifamResolved.matchedTitle} · Episode ${episode}`}
                                startAt={resumeAt}
                                onEvent={handleAnyFilmEvent}
                                onFallbackRequested={() =>
                                    changeProvider(
                                        anifamEnabled
                                            ? "anifam"
                                            : castleEnabled
                                                ? "castle"
                                                : "megaplay"
                                    )
                                }
                            />
                        ) : (
                            <AnyFilmHlsPlayer
                                key={`${anifamResolved.selectedSource.sourceId}:${anifamResolved.selectedSource.streamUrl}`}
                                source={anifamResolved.selectedSource}
                                anilistId={animeId}
                                episode={episode}
                                title={`${anifamResolved.matchedTitle} · Episode ${episode}`}
                                startAt={resumeAt}
                                onEvent={handleAnyFilmEvent}
                                onFallbackRequested={() =>
                                    changeProvider(
                                        selectedProviderId === "castle" && anifamEnabled
                                            ? "anifam"
                                            : "megaplay"
                                    )
                                }
                            />
                        )
                    ) : anifamError ? (
                        <div className="anime-watch-page__player-state anime-watch-page__anifam-state">
                            <span className="anime-watch-page__signal">
                                FEED // UNAVAILABLE
                            </span>
                            <p>{anifamError}</p>
                            <div className="anime-watch-page__anifam-actions">
                                <button
                                    type="button"
                                    onClick={() => setAnifamRetryToken((n) => n + 1)}
                                >
                                    Retry{" "}
                                    {selectedProviderId === "moviebox"
                                        ? "MovieBox"
                                        : selectedProviderId === "castle"
                                            ? "Castle"
                                            : "AniFam"}
                                </button>
                                <button
                                    type="button"
                                    onClick={() => changeProvider("megaplay")}
                                >
                                    Switch to MegaPlay
                                </button>
                            </div>
                        </div>
                    ) : (
                        <div className="anime-watch-page__player-state">
                            <span>
                                {anifamLoading
                                    ? `Locating the ${
                                        selectedProviderId === "moviebox"
                                            ? "MovieBox"
                                            : selectedProviderId === "castle"
                                                ? "Castle"
                                                : "AniFam"
                                    } feed...`
                                    : "Restoring your place..."}
                            </span>
                        </div>
                    )
                ) : player ? (
                    <AnimeVideoPlayer
                        key={`${selectedProviderId}:${player.url}`}
                        url={player.url}
                        title={player.title}
                        onEvent={handlePlayerEvent}
                    />
                ) : (
                    <div className="anime-watch-page__player-state">
                        <span>
                            {progressReady
                                ? "Preparing player..."
                                : "Restoring your place..."}
                        </span>
                    </div>
                )}
            </section>

            <section className="anime-watch-page__controls">
                {/* EPISODE CONTROLS */}

                <div className="anime-watch-page__episode-controls">
                    <button
                        type="button"
                        className="anime-watch-page__control"
                        disabled={episode <= 1}
                        onClick={() =>
                            changeEpisode(episode - 1)
                        }
                        aria-label="Previous episode"
                    >
                        <ChevronLeft size={21} />

                        <span>Previous</span>
                    </button>

                    <div className="anime-watch-page__episode">
                        <span>EP</span>

                        <strong>{String(episode).padStart(2, "0")}</strong>
                    </div>

                    <button
                        type="button"
                        className="anime-watch-page__control"
                        onClick={() =>
                            changeEpisode(episode + 1)
                        }
                        aria-label="Next episode"
                    >
                        <span>Next</span>

                        <ChevronRight size={21} />
                    </button>
                </div>

                {/* LANGUAGE */}

                <div className="anime-watch-page__language">
                    <Languages size={18} />

                    <div className="anime-watch-page__language-switch">
                        <button
                            type="button"
                            className={
                                language === "sub"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeLanguage("sub")
                            }
                        >
                            SUB
                        </button>

                        <button
                            type="button"
                            className={
                                language === "dub"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeLanguage("dub")
                            }
                        >
                            DUB
                        </button>
                    </div>
                </div>

                {/* PROVIDER */}

                <div className="anime-watch-page__provider">
                    <span className="anime-watch-page__provider-label">
                        PROVIDER
                    </span>

                    <div className="anime-watch-page__provider-switch">
                        <button
                            type="button"
                            className={
                                selectedProviderId === "megaplay"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeProvider("megaplay")
                            }
                        >
                            MegaPlay
                        </button>

                        <button
                            type="button"
                            className={
                                selectedProviderId === "vidnest-anime"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeProvider("vidnest-anime")
                            }
                        >
                            VidNest
                        </button>

                        <button
                            type="button"
                            className={
                                selectedProviderId === "vidnest-animepahe"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeProvider("vidnest-animepahe")
                            }
                        >
                            AnimePahe
                        </button>

                        <button
                            type="button"
                            className={
                                selectedProviderId === "vidly-anime"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeProvider("vidly-anime")
                            }
                        >
                            Vidly
                        </button>

                        <button
                            type="button"
                            className={
                                selectedProviderId === "framextv"
                                    ? "active"
                                    : ""
                            }
                            onClick={() =>
                                changeProvider("framextv")
                            }
                        >
                            frameXTV
                        </button>

                        {anifamEnabled && (
                            <button
                                type="button"
                                className={
                                    selectedProviderId === "anifam"
                                        ? "active"
                                        : ""
                                }
                                onClick={() =>
                                    changeProvider("anifam")
                                }
                            >
                                AniFam
                            </button>
                        )}

                        {castleEnabled && (
                            <button
                                type="button"
                                className={
                                    selectedProviderId === "castle"
                                        ? "active"
                                        : ""
                                }
                                onClick={() =>
                                    changeProvider("castle")
                                }
                            >
                                Castle
                            </button>
                        )}

                        {movieboxEnabled && (
                            <button
                                type="button"
                                className={
                                    selectedProviderId === "moviebox"
                                        ? "active"
                                        : ""
                                }
                                onClick={() =>
                                    changeProvider("moviebox")
                                }
                            >
                                MovieBox
                            </button>
                        )}

                        {anivexaEnabled && (
                            <button
                                type="button"
                                className={
                                    selectedProviderId === "anivexa"
                                        ? "active"
                                        : ""
                                }
                                onClick={() =>
                                    changeProvider("anivexa")
                                }
                            >
                                Anivexa
                            </button>
                        )}
                    </div>
                </div>
            </section>

            {selectedProviderId === "anivexa" && anivexaEnabled && (
                <section className="anime-watch-page__anivexa-panel">
                    {anivexaPlan &&
                        "warning" in anivexaPlan &&
                        anivexaPlan.warning && (
                            <p className="anime-watch-page__anivexa-notice">
                                {anivexaPlan.warning}
                            </p>
                        )}

                    {anivexaProviders.length > 0 && (
                        <div className="anime-watch-page__anivexa-row">
                            <span className="anime-watch-page__provider-label">
                                ANIVEXA SOURCES
                            </span>
                            <div className="anime-watch-page__provider-switch">
                                {anivexaProviders.map((info) => {
                                    const cached =
                                        anivexaEpisodesByProvider[`${animeId}:${info.provider}`];
                                    const count = cached
                                        ? (language === "dub"
                                            ? cached.dub.length
                                            : cached.sub.length)
                                        : null;
                                    const disabled = !info.enabled || info.cooling_down;
                                    return (
                                        <button
                                            key={info.provider}
                                            type="button"
                                            disabled={disabled}
                                            className={
                                                selectedAnivexaProvider === info.provider
                                                    ? "active"
                                                    : ""
                                            }
                                            title={
                                                info.cooling_down
                                                    ? `${info.display_name} cooling down`
                                                    : info.display_name
                                            }
                                            onClick={() =>
                                                selectAnivexaSubProvider(info.provider)
                                            }
                                        >
                                            {info.display_name}
                                            {count !== null ? ` (${count})` : ""}
                                        </button>
                                    );
                                })}
                            </div>
                        </div>
                    )}

                    {activeAnivexaEpisodes.length > 0 && (
                        <div className="anime-watch-page__anivexa-episodes">
                            {activeAnivexaEpisodes.map((ep) => (
                                <button
                                    key={ep.episode_id}
                                    type="button"
                                    className={
                                        Number(ep.number) === episode
                                            ? "active"
                                            : ""
                                    }
                                    title={ep.title ?? `Episode ${ep.number}`}
                                    onClick={() =>
                                        changeEpisode(Number(ep.number))
                                    }
                                >
                                    <strong>{String(ep.number).padStart(2, "0")}</strong>
                                    {ep.title && <span>{ep.title}</span>}
                                </button>
                            ))}
                        </div>
                    )}
                </section>
            )}
        </div>
    );
}
