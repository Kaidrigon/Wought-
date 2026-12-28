import {
    createCloudBackedEngineClient,
    type CloudEngineRawProvider,
    type CloudEngineRawStream,
    type CloudEngineTransport,
    type LocalEngineClient,
} from "../../platform";

const CLOUD_STREAMING_DECOMMISSIONED_ERROR =
    "Cloud streaming and proxy transport are decommissioned (Step P2). Use a device-local engine or direct embed provider.";

/**
 * Step P2: Cloud streaming and proxy transport have been detached from Render
 * and Vercel. This transport no longer invokes `/integrations/anyfilm/*`,
 * `/integrations/anivexa/*`, or any backend media proxy endpoint.
 *
 * Step 1.1 engine contracts remain intact for future device-local native
 * adapters (Android Kotlin + Media3, macOS Tauri + Rust).
 */
export function createWoughtCloudEngineTransport(): CloudEngineTransport {
    return {
        async listProviders(): Promise<CloudEngineRawProvider[]> {
            return [];
        },

        async search() {
            throw new Error(CLOUD_STREAMING_DECOMMISSIONED_ERROR);
        },

        async getDetails() {
            throw new Error(CLOUD_STREAMING_DECOMMISSIONED_ERROR);
        },

        async getEpisodes() {
            throw new Error(CLOUD_STREAMING_DECOMMISSIONED_ERROR);
        },

        async getStreams(): Promise<CloudEngineRawStream[]> {
            throw new Error(CLOUD_STREAMING_DECOMMISSIONED_ERROR);
        },
    };
}

export function createWoughtCloudEngineClient(): LocalEngineClient {
    return createCloudBackedEngineClient({
        transport: createWoughtCloudEngineTransport(),
    });
}
