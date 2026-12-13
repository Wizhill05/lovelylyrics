// One short line that explains an empty screen. Shared by the themes.

export function statusText(b) {
    if (!b.connected) {
        return "Looking for the lovelylyrics helper on this computer…";
    }
    if (b.bridge === "missing") return "The helper cannot find its player bridge. Run install.sh again.";
    if (b.bridge === "failing") return "The helper cannot reach your music players (D-Bus). Retrying…";
    if (!b.hasTrack) return "Play a song to see synced lyrics";
    if (b.lyricState === "offline") return "Network lost: retrying automatically when reconnected";
    if (b.retrying || b.alt === "getting") return "Fetching synced lyrics…";
    return "No synced lyrics available yet";
}
