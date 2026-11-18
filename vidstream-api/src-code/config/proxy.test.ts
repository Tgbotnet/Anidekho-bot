import assert from "node:assert/strict";
import test from "node:test";
import axios from "axios";
import { getGlobalDispatcher } from "undici";
import { client } from "./axois";
import { configureProxy, shouldBypassProxy } from "./proxy";


test("NO_PROXY matches local hosts, domain suffixes and explicit ports", () => {
    process.env.NO_PROXY = ".example.com,api.other.test:8443";

    assert.equal(shouldBypassProxy("http://localhost:4030/api"), true);
    assert.equal(shouldBypassProxy("https://cdn.example.com/file"), true);
    assert.equal(shouldBypassProxy("https://example.com/file"), true);
    assert.equal(shouldBypassProxy("https://api.other.test:8443/file"), true);
    assert.equal(shouldBypassProxy("https://api.other.test/file"), false);
    assert.equal(shouldBypassProxy("https://example.net/file"), false);
});


test("Axios honors NO_PROXY and legacy clients receive proxy environment", async (t) => {
    process.env.PROXY_URL = "http://user%40example:p%40ss@proxy.example:8080";
    process.env.NO_PROXY = "direct.example";
    configureProxy();
    t.after(async () => getGlobalDispatcher().close());

    assert.equal(process.env.HTTPS_PROXY, process.env.PROXY_URL);
    assert.equal(process.env.https_proxy, process.env.PROXY_URL);
    assert.match(process.env.NO_PROXY || "", /direct\.example/);
    assert.match(process.env.NO_PROXY || "", /127\.0\.0\.1/);

    async function capturedProxy(target: string) {
        let captured: unknown;
        await axios.get(target, {
            adapter: async (config) => {
                captured = config.proxy;
                return {
                    data: null,
                    status: 200,
                    statusText: "OK",
                    headers: {},
                    config,
                };
            },
        });
        return captured;
    }

    assert.equal(await capturedProxy("http://localhost:4030/api"), false);
    assert.equal(await capturedProxy("https://direct.example/file"), false);
    assert.deepEqual(await capturedProxy("https://media.example/file"), {
        protocol: "http",
        host: "proxy.example",
        port: 8080,
        auth: { username: "user@example", password: "p@ss" },
    });
    assert.equal(client.defaults.proxy !== false, true);
});
