import { NextFunction, Request, Response, type Express } from 'express';

import {
    getHomeController,
    getSearchController,
    getMovieDetailsController,
    getMovieEpisodesController,
    getMovieSeasonsController,
    getMovieEpisodeServersController,
    getMovieEpisodeSourcesController,
    proxyHlsController,
    proxyVttController,
} from "../controllers/index";
import { RabbitStream } from "../parsers/index";

export default (app: Express) => {
    app.get('/health', (_req: Request, res: Response) => {
        res.json({ ok: true, service: 'vidstream-api', timestamp: new Date().toISOString() });
    });

    app.get('/decrypt', async (req: Request, res: Response) => {
        const targetUrl = (req.query.url as string || '').trim();
        if (!targetUrl || (!targetUrl.startsWith('http://') && !targetUrl.startsWith('https://'))) {
            res.status(400).json({ error: 'Missing or invalid url parameter' });
            return;
        }
        try {
            const result = await RabbitStream(targetUrl, (req.query.site as string) || process.env.VIDSTREAM_SRC_URL || "https://vidstream.to");
            res.json(result);
        } catch (error: any) {
            res.status(500).json({ error: error.message });
        }
    });

    app.use(verboseMessageOnHit);

	app.get('/home', (req: Request, res: Response) => catchExceptions(req, res, getHomeController));

    app.get("/search", (req: Request, res: Response) => catchExceptions(req, res, getSearchController));

    app.get("/movie/:id", (req: Request, res: Response) => catchExceptions(req, res, getMovieDetailsController));

    app.get("/movie/:id/seasons", (req: Request, res: Response) => catchExceptions(req, res, getMovieSeasonsController));
    app.get("/movie/:id/episodes", (req: Request, res: Response) => catchExceptions(req, res, getMovieEpisodesController));

    app.get("/movie/:id/servers", (req: Request, res: Response) => catchExceptions(req, res, getMovieEpisodeServersController));
    app.get("/movie/:id/sources", (req: Request, res: Response) => catchExceptions(req, res, getMovieEpisodeSourcesController));

    app.get("/proxy/hls", (req: Request, res: Response) => catchExceptions(req, res, proxyHlsController));
    app.get("/proxy/vtt", (req: Request, res: Response) => catchExceptions(req, res, proxyVttController));
}

async function catchExceptions(req: Request, res: Response, fn: (req: Request, res: Response) => any) {
    try {
        await fn(req, res);
    } catch (error) {
        console.log("\x1b[31m%s\x1b[0m", error);
        res.status(500).json({ kind: error.name, error: error.message });
    }
}

function verboseMessageOnHit(req: Request, _: Response, next: NextFunction) {
    const date = new Date();
    console.log(`${String(date.getDate()).padStart(2, "0")}-${String(date.getMonth()).padStart(2, "0")}-${String(date.getFullYear()).padStart(2, "0")} ${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}:${String(date.getSeconds()).padStart(2, "0")}, ${req.ip} ${req.url}`);
    next();
}