"use strict";

const NudgeSession = (() => {
    const tokenKey = "nudge_session_token";
    let renewal;

    const withSessionLock = (operation) => navigator.locks
        ? navigator.locks.request("nudge-auth-session", operation) : operation();

    function refresh(failedToken, userId) {
        if (renewal) return renewal;
        renewal = withSessionLock(async () => {
            const current = localStorage.getItem(tokenKey);
            if (current !== failedToken) return userId && localStorage.getItem("nudge_user_id") === userId ? current : null;
            const response = await fetch("/api/auth/refresh", { method: "POST" });
            if (response.status === 401) return null;
            if (!response.ok) throw new Error("Couldn’t renew your session. Try again.");
            const { session_token, user_id } = await response.json();
            if (!session_token || !user_id || (userId && user_id !== userId)) return null;
            if (localStorage.getItem(tokenKey) !== failedToken) return null;
            localStorage.setItem(tokenKey, session_token);
            localStorage.setItem("nudge_user_id", user_id);
            return session_token;
        }).finally(() => { renewal = null; });
        return renewal;
    }

    async function authenticatedFetch(path, options = {}) {
        const url = new URL(path, location.href);
        if (url.origin !== location.origin) throw new Error("Nudge sessions are limited to this site.");
        const token = localStorage.getItem(tokenKey);
        const userId = localStorage.getItem("nudge_user_id");
        const headers = new Headers(options.headers);
        if (token) headers.set("Authorization", `Bearer ${token}`);
        const response = await fetch(url, { ...options, headers });
        if (response.status !== 401 || !token) return response;
        if (url.pathname === "/api/auth/change-password" &&
            (await response.clone().json().catch(() => ({}))).message === "Current password is incorrect") return response;
        const updated = await refresh(token, userId);
        if (!updated || (userId && localStorage.getItem("nudge_user_id") !== userId)) return response;
        headers.set("Authorization", `Bearer ${updated}`);
        return fetch(url, { ...options, headers });
    }

    function logout() {
        return withSessionLock(async () => {
            try {
                await fetch("/api/auth/logout", { method: "POST" });
            } finally {
                localStorage.removeItem(tokenKey);
                localStorage.removeItem("nudge_user_id");
            }
        });
    }

    return { fetch: authenticatedFetch, logout };
})();
