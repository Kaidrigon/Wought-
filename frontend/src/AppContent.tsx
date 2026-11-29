
import {
    Routes,
    Route,
    Navigate,
    useLocation,
} from "react-router-dom";

import AppLayout from "./components/layout/AppLayout/AppLayout";

import LoginPage from "./pages/LoginPage";
import RegisterPage from "./pages/RegisterPage";

import SearchPage from "./pages/SearchPage";
import DetailPage from "./pages/DetailPage";
import SeasonPage from "./pages/SeasonPage";
import PersonDetailPage from "./pages/PersonDetailPage";
import WatchPage from "./pages/WatchPage";
import AnimeWatchPage from "./pages/AnimeWatchPage";
import DMCAPage from "./pages/DMCAPage";

import CinemaPage from "./pages/CinemaPage";
import AnimePage from "./pages/AnimePage";

import MoviesPage from "./pages/MoviesPage";
import AnimeMoviesPage from "./pages/AnimeMoviesPage";

import TVShowsPage from "./pages/TVShowsPage";
import AnimeTVShowsPage from "./pages/AnimeTVShowsPage";

import MyListPage from "./pages/MyListPage";
import SettingsPage from "./pages/SettingsPage";

export default function AppContent() {
    const location = useLocation();

    const isAuthRoute =
        location.pathname === "/login" ||
        location.pathname === "/register";

    // AUTHENTICATION — WITHOUT APP LAYOUT
    if (isAuthRoute) {
        return (
            <Routes>
                <Route
                    path="/login"
                    element={<LoginPage />}
                />

                <Route
                    path="/register"
                    element={<RegisterPage />}
                />
            </Routes>
        );
    }

    // STREAMING APPLICATION — WITH APP LAYOUT
    return (
        <AppLayout>
            <Routes>

                {/* ROOT */}
                <Route
                    path="/"
                    element={
                        <Navigate
                            to="/cinema"
                            replace
                        />
                    }
                />

                {/* HOME */}
                <Route
                    path="/cinema"
                    element={<CinemaPage />}
                />

                <Route
                    path="/anime"
                    element={<AnimePage />}
                />

                {/* LEGAL */}
                <Route
                    path="/dmca"
                    element={<DMCAPage />}
                />

                {/* MOVIES */}
                <Route
                    path="/cinema/movies"
                    element={<MoviesPage />}
                />

                <Route
                    path="/anime/movies"
                    element={<AnimeMoviesPage />}
                />

                {/* TV */}
                <Route
                    path="/cinema/tv"
                    element={<TVShowsPage />}
                />

                <Route
                    path="/anime/tv"
                    element={<AnimeTVShowsPage />}
                />

                {/* MY LIST */}
                <Route
                    path="/cinema/my-list"
                    element={<MyListPage />}
                />

                <Route
                    path="/anime/my-list"
                    element={<MyListPage />}
                />

                {/* SETTINGS */}
                <Route
                    path="/cinema/settings"
                    element={<SettingsPage />}
                />

                <Route
                    path="/anime/settings"
                    element={<SettingsPage />}
                />
                {/* GENERAL SETTINGS */}
<Route
    path="/settings"
    element={<SettingsPage />}
/>

                {/* SEARCH */}
                <Route
                    path="/cinema/search"
                    element={<SearchPage />}
                />

                <Route
                    path="/anime/search"
                    element={<SearchPage />}
                />

                {/* DETAIL PAGES */}
                <Route
                    path="/cinema/movie/:id"
                    element={<DetailPage />}
                />

                <Route
                    path="/cinema/tv/:id"
                    element={<DetailPage />}
                />

                <Route
                    path="/anime/movie/:id"
                    element={<DetailPage />}
                />

                <Route
                    path="/anime/tv/:id"
                    element={<DetailPage />}
                />

                {/* WATCH — CINEMA */}
                <Route
                    path="/cinema/movie/:id/watch"
                    element={<WatchPage />}
                />

                <Route
                    path="/cinema/tv/:id/watch"
                    element={<WatchPage />}
                />

                <Route
                    path="/cinema/tv/:tv_id/season/:season_number/episode/:episode_number/watch"
                    element={<WatchPage />}
                />

                {/* WATCH — ANIME */}
                <Route
                    path="/anime/anime/:id/watch"
                    element={<AnimeWatchPage />}
                />

                {/* PERSON DETAILS */}
                <Route
                    path="/cinema/person/:id"
                    element={<PersonDetailPage />}
                />

                <Route
                    path="/anime/person/:id"
                    element={<PersonDetailPage />}
                />

                {/* TV SEASON */}
                <Route
                    path="/cinema/tv/:tv_id/season/:season_number"
                    element={<SeasonPage />}
                />

            </Routes>
        </AppLayout>
    );
}
