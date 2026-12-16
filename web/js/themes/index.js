// The theme list. Themes load on first use, so the page starts with only the one it shows.

export const THEMES = [
    { id: "brat", label: "Brat", sublabel: "Minimal: the current word only", load: () => import("./brat.js") },
    { id: "sheet", label: "Lyric sheet", sublabel: "The whole song, line by line", load: () => import("./sheet.js") },
    { id: "chalk", label: "Chalk", sublabel: "Hand-drawn words that act", load: () => import("./chalk.js") },
    { id: "classic", label: "Classic", sublabel: "Cover, controls and the lyric sheet", load: () => import("./classic.js") },
    { id: "word", label: "Word", sublabel: "Typed on an old monitor", load: () => import("./word.js") },
    { id: "tunnel", label: "Tunnel", sublabel: "Night drive, lyrics on the ceiling", load: () => import("./tunnel.js") },
];

export async function loadTheme(id) {
    const t = THEMES.find((x) => x.id === id) || THEMES[0];
    return (await t.load()).default;
}
