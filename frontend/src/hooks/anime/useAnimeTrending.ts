
import { useEffect, useState } from "react";

import { apiFetch } from "../../services/api/api";
import { anilistRequestManager } from "../../services/api/anilistRequestManager";
import type { AnimeData } from "../../types/anime";

interface UseAnimeTrendingReturn {
    anime: AnimeData[];
    loading: boolean;
    error: string | null;
}

export default function useAnimeTrending(): UseAnimeTrendingReturn {
    const [anime, setAnime] = useState<AnimeData[]>([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);

    useEffect(() => {
        let cancelled = false;

        async function fetchTrendingAnime() {
            try {
                setLoading(true);
                setError(null);

                const data = await anilistRequestManager.run<AnimeData[]>(
                    "trending",
                    "/trending/anime?page=1",
                    () => apiFetch("/trending/anime?page=1")
                );

                if (!Array.isArray(data)) {
                    throw new Error("Unexpected trending anime response.");
                }

                if (!cancelled) {
                    setAnime(data);
                }
            } catch (err) {
                if (!cancelled) {
                    setError(
                        err instanceof Error
                            ? err.message
                            : "Something went wrong while loading anime."
                    );
                }
            } finally {
                if (!cancelled) {
                    setLoading(false);
                }
            }
        }

        fetchTrendingAnime();

        return () => {
            cancelled = true;
        };
    }, []);

    return { anime, loading, error };
}
