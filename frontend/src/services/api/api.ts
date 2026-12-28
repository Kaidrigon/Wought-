import { getApiBaseUrl, getAuthToken } from "../../platform";

export const API_BASE_URL = getApiBaseUrl();

export async function apiFetch(
    endpoint: string,
    options: RequestInit = {}
) {

    const token = getAuthToken();

    const response = await fetch(
        `${API_BASE_URL}${endpoint}`,
        {

            ...options,

            headers: {

                ...(options.headers ?? {}),

                ...(token
                    ? {
                        Authorization:
                            `Bearer ${token}`,
                    }
                    : {}),

            },

        }
    );

    return response;

}