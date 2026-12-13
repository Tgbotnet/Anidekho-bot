import { Request, Response } from "express";
import { URL as EnvURL } from "../config/server";
import { isValidProxyUrl, isValidFinalUrl } from "../utils/security";

// GET /proxy/hls?url=string
export default async function (req: Request, res: Response) {
    const url = req.query.url as string;
    if (!url) {
        res.status(400).send('Missing URL parameter');
        return;
    }

    if (!isValidProxyUrl(url)) {
        res.status(403).send('Forbidden: Invalid or unapproved proxy target');
        return;
    }

    if (url.endsWith('.m3u8'))
        await m3u8(url, req, res);
    else
        await handleResourceRequest(url, req, res);
}

async function m3u8(url: string, req: Request, res: Response) {
    const Url = new URL(url);

    const response = await fetch(url, {
        signal: AbortSignal.timeout(15000),
        headers: {
            'user-agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:142.0) Gecko/20100101 Firefox/142.0',
            'accept': '*/*',
            'accept-language': 'en-US,en;q=0.9',
            'cache-control': 'no-cache',
            'pragma': 'no-cache',
            'connection': 'keep-alive',
            'upgrade-insecure-requests': '1',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'referer': 'https://streameeeeee.site/',
            'origin': 'https://streameeeeee.site',
            'host': Url.host,
        }
    });

    // V2 #22: redirect-chain re-validation — fetch() follows redirects, so
    // the final URL must still be allowlisted before we proxy its body.
    try {
        const finalUrl = (response as any).url || url;
        if (finalUrl && finalUrl !== url && !isValidFinalUrl(finalUrl)) {
            console.log(`[HLS PROXY] [BLOCKED REDIRECT]: ${url} -> ${finalUrl}`);
            res.status(403).send('Forbidden: redirect target not allowlisted');
            return;
        }
    } catch { /* fail-open to original behaviour only for validation errors */ }

    console.log(`[HLS PROXY] [M3U8] [${response.status}]: ${Url.host} - ${url}`);

    const body = await response.text();

    const bodySplit = body.split("\n");
    let responseBody = '';
    bodySplit.forEach(line => {
        const trimmed = line.trim();
        const rawSegment = trimmed.split('/').pop() || 'segment';
        const fileName = rawSegment.split('?')[0] || 'segment';
        if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
            line = `${EnvURL}/proxy/hls/?url=${encodeURIComponent(trimmed)}&filename=${encodeURIComponent(fileName)}`;
        } else if (trimmed && !trimmed.startsWith("#")) {
            const absUrl = new URL(trimmed, url).toString();
            line = `${EnvURL}/proxy/hls/?url=${encodeURIComponent(absUrl)}&filename=${encodeURIComponent(fileName)}`;
        }
        responseBody += line + "\n";
    });

    const skipHeaders = new Set(['content-length', 'content-encoding', 'transfer-encoding', 'content-type']);
    for (const [key, value] of response.headers.entries()) {
        if (!skipHeaders.has(key.toLowerCase())) {
            res.setHeader(key, value);
        }
    }
    res.setHeader('access-control-allow-origin', '*');
    res.setHeader('content-type', 'application/vnd.apple.mpegurl');

    res.send(responseBody);
}

async function handleResourceRequest(url: string, req: Request, res: Response) {
    const Url = new URL(url);

    const response = await fetch(url, {
        signal: AbortSignal.timeout(20000),
        headers: {
            'user-agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:142.0) Gecko/20100101 Firefox/142.0',
            'accept': '*/*',
            'accept-language': 'en-US,en;q=0.9',
            'cache-control': 'no-cache',
            'pragma': 'no-cache',
            'connection': 'keep-alive',
            'upgrade-insecure-requests': '1',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'referer': 'https://streameeeeee.site/',
            'origin': 'https://streameeeeee.site',
            'host': Url.host,
        }
    });

    // V2 #22: redirect-chain re-validation for segments as well.
    try {
        const finalUrl = (response as any).url || url;
        if (finalUrl && finalUrl !== url && !isValidFinalUrl(finalUrl)) {
            console.log(`[HLS PROXY] [BLOCKED REDIRECT]: ${url} -> ${finalUrl}`);
            res.status(403).send('Forbidden: redirect target not allowlisted');
            return;
        }
    } catch {}

    console.log(`[HLS PROXY] [VIDEO SEGMENT] [${response.status}]: ${Url.host}`);

    if (!response.ok) {
        res.status(response.status).send();
        return;
    }

    const safeHeaders = ['content-type', 'access-control-allow-origin', 'cache-control', 'expires'];
    for (const [key, value] of response.headers.entries()) {
        if (safeHeaders.includes(key.toLowerCase())) {
            res.setHeader(key, value);
        }
    }
    res.setHeader('access-control-allow-origin', '*');

    const responseBody = await response.arrayBuffer();
    res.send(Buffer.from(responseBody));
    res.end();
}
