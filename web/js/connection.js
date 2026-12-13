// The WebSocket to the desktop helper.
//
// Served by the helper (http://127.0.0.1:<port>/): connect to the same address right away.
// Served from anywhere else: connect to http://127.0.0.1:<helperPort> only after a click, because
// Chrome asks the user before a public page may reach this computer (Local Network Access).

export function servedByHelper() {
    return location.protocol === "http:" && (location.hostname === "127.0.0.1" || location.hostname === "localhost");
}

export class Connection {
    constructor(backend, settings) {
        this.backend = backend;
        this.settings = settings;
        this.ws = null;
        this.retries = 0;
        this.timer = 0;
        this.wanted = false;
        this.everConnected = false;
        backend.send = (obj) => this.send(obj);
    }

    get base() {
        return servedByHelper() ? location.origin : `http://127.0.0.1:${this.settings.get("helperPort")}`;
    }

    // Cover paths from the helper are relative to it.
    resolve(url) {
        return url && url.startsWith("/cover/") ? this.base + url : url;
    }

    start() {
        this.wanted = true;
        this.open();
    }

    open() {
        clearTimeout(this.timer);
        if (!this.wanted || (this.ws && this.ws.readyState <= 1)) return;
        let ws;
        try {
            ws = new WebSocket(this.base.replace(/^http/, "ws") + "/ws");
        } catch (e) {
            this.retry();
            return;
        }
        this.ws = ws;
        ws.onopen = () => {
            this.retries = 0;
            this.everConnected = true;
            this.backend.setConnected(true);
        };
        ws.onmessage = (ev) => {
            if (typeof ev.data !== "string") return;
            let msg;
            try {
                msg = JSON.parse(ev.data);
            } catch (e) {
                return;
            }
            if (msg && typeof msg === "object" && typeof msg.type === "string") {
                this.backend.handle(msg);
            }
        };
        ws.onclose = () => {
            if (this.ws !== ws) return;
            this.ws = null;
            this.backend.setConnected(false);
            this.retry();
        };
        ws.onerror = () => {}; // onclose follows
    }

    retry() {
        if (!this.wanted) return;
        const delay = Math.min(10000, 500 * 2 ** Math.min(this.retries, 5));
        this.retries += 1;
        this.timer = setTimeout(() => this.open(), delay);
    }

    send(obj) {
        if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
        this.ws.send(JSON.stringify(obj));
        return true;
    }

    // The tab came back to the front: ask for fresh state rather than trusting an old clock.
    sync() {
        if (!this.send({ cmd: "sync" })) this.open();
    }
}
