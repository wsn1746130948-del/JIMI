/*
 * Optional MusicFree lyric provider, loaded by MusicFree's own plugin manager.
 * JIMI Android works independently. Nothing here connects to a JIMI account,
 * exposes files, or attempts to play a song outside its authorized library.
 */
const axios = require('axios');

async function read(path, params) {
    const response = await axios.get('https://lrclib.net' + path, {
        params: params || {},
        timeout: 7000,
        headers: { Accept: 'application/json' },
        maxRedirects: 0,
        maxContentLength: 1536 * 1024,
    });
    return response.data;
}

function text(value) {
    return typeof value === 'string' ? value.trim() : '';
}

function same(a, b) {
    return text(a).toLowerCase().replace(/\s+/g, '') === text(b).toLowerCase().replace(/\s+/g, '');
}

module.exports = {
    platform: 'JIMI 同步词',
    author: 'JIMI',
    version: '1.0.0',
    description: '向 LRCLIB 查询带时间轴的歌词。仅提供歌词，未提供音频。',
    supportedSearchType: ['lyric'],

    async search(query, page, type) {
        const result = { isEnd: true, data: [] };
        query = text(query);
        if (type !== 'lyric' || page > 1 || !query || query.length > 120) return result;
        try {
            const rows = await read('/api/v2/search', { q: query });
            if (!Array.isArray(rows)) return result;
            const ids = new Set();
            for (const row of rows.slice(0, 20)) {
                if (!row || row.hasSyncedLyrics !== true || row.instrumental ||
                    !Number.isSafeInteger(row.id) || row.id < 1 || ids.has(row.id) ||
                    !text(row.trackName) || !text(row.artistName) ||
                    !Number.isFinite(row.duration) || row.duration <= 0) continue;
                ids.add(row.id);
                result.data.push({
                    id: String(row.id), title: text(row.trackName), artist: text(row.artistName),
                    album: text(row.albumName), duration: row.duration,
                });
            }
        } catch (_) {
            // Keep other configured providers available if this one is offline.
        }
        return result;
    },

    async getLyric(item) {
        if (!item || !/^[1-9][0-9]{0,14}$/.test(String(item.id)) ||
            !text(item.title) || !text(item.artist)) return null;
        try {
            const row = await read('/api/get/' + item.id);
            if (!row || String(row.id) !== String(item.id) || row.instrumental ||
                !same(row.trackName, item.title) || !same(row.artistName, item.artist) ||
                !Number.isFinite(row.duration) || !Number.isFinite(item.duration) ||
                Math.abs(item.duration - row.duration) > 2) return null;
            const lrc = text(row.syncedLyrics);
            if (lrc.length > 256 * 1024 || !/\[\d{1,4}:[0-5]\d(?:[.:]\d{1,3})?\]/.test(lrc)) return null;
            return { rawLrc: lrc.replace(/<\d{1,4}:\d{1,2}(?:[.:]\d{1,3})?>/g, '') };
        } catch (_) {
            return null;
        }
    },
};
