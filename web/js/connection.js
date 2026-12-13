// The WebSocket to the desktop helper.
//
// The page is only ever served by the helper itself, so it always connects to
// its own origin (location.origin) right away.

export class Connection {
    constructor(backend) {
        this.backend = backend;
        this.ws = null;
        this.retries = 0;
        this.timer = 0;
        this.wanted = false;
        this.everConnected = false;
        backend.send = (obj) => this.send(obj);
    }

    get base() {
        return location.origin;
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
