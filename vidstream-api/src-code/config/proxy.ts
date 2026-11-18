import axios, { type AxiosInstance, type AxiosProxyConfig } from "axios";
import { EnvHttpProxyAgent, setGlobalDispatcher } from "undici";
import { client } from "./axois";

const DEFAULT_NO_PROXY = ["localhost", "127.0.0.1", "::1", "mongo", "vidstream-api"];

function noProxyEntries(): string[] {
    const configured = (process.env.NO_PROXY || process.env.no_proxy || "")
        .split(",")
        .map((entry) => entry.trim())
        .filter(Boolean);
    return [...new Set([...configured, ...DEFAULT_NO_PROXY])];
}

/** Apply standard NO_PROXY host/domain/port rules to an absolute target URL. */
export function shouldBypassProxy(target: string | URL): boolean {
    const url = target instanceof URL ? target : new URL(target);
    const hostname = url.hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");
    const port = url.port || (url.protocol === "https:" ? "443" : "80");

    return noProxyEntries().some((rawEntry) => {
        const entry = rawEntry.toLowerCase();
        if (entry === "*") return true;

        let host = entry;
        let entryPort = "";
        const ipv6 = entry.match(/^\[([^\]]+)\](?::(\d+))?$/);
        if (ipv6) {
            host = ipv6[1];
            entryPort = ipv6[2] || "";
        } else if (entry.split(":").length === 2) {
            const separator = entry.lastIndexOf(":");
            host = entry.slice(0, separator);
            entryPort = entry.slice(separator + 1);
        }

        const domain = host.replace(/^\./, "").replace(/\.$/, "");
        const hostMatches = hostname === domain || hostname.endsWith(`.${domain}`);
        return hostMatches && (!entryPort || entryPort === port);
    });
}

function configureAxios(instance: AxiosInstance, proxy: AxiosProxyConfig): void {
    instance.defaults.proxy = proxy;
    instance.interceptors.request.use((config) => {
        try {
            if (shouldBypassProxy(new URL(config.url || "", config.baseURL))) {
                config.proxy = false;
            }
        } catch {
            // Keep the configured proxy for malformed or unresolved request URLs.
        }
        return config;
    });
}

/** Route Axios, native fetch and legacy request users through PROXY_URL. */
export function configureProxy(): void {
    const rawProxy = process.env.PROXY_URL || process.env.HTTPS_PROXY || process.env.HTTP_PROXY;
    if (!rawProxy) return;

    const proxy = new URL(rawProxy);
    if (proxy.protocol !== "http:" && proxy.protocol !== "https:") {
        throw new Error("PROXY_URL must use http:// or https://");
    }

    const noProxy = noProxyEntries().join(",");
    for (const key of ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"]) {
        process.env[key] = rawProxy;
    }
    process.env.NO_PROXY = noProxy;
    process.env.no_proxy = noProxy;

    const username = decodeURIComponent(proxy.username);
    const password = decodeURIComponent(proxy.password);
    const auth = proxy.username || proxy.password ? { username, password } : undefined;
    const axiosProxy: AxiosProxyConfig = {
        protocol: proxy.protocol.slice(0, -1),
        host: proxy.hostname,
        port: Number(proxy.port || (proxy.protocol === "https:" ? 443 : 80)),
        ...(auth ? { auth } : {}),
    };

    // Controllers use the default Axios export; the shared client has its own
    // defaults and interceptors, so configure both explicitly.
    configureAxios(axios, axiosProxy);
    configureAxios(client, axiosProxy);

    // Undici's environment-aware dispatcher selects proxy versus direct for
    // every native fetch origin and therefore observes NO_PROXY automatically.
    setGlobalDispatcher(new EnvHttpProxyAgent({
        httpProxy: rawProxy,
        httpsProxy: rawProxy,
        noProxy,
    }));
}
