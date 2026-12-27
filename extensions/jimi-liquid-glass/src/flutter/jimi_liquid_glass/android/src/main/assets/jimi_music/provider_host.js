// JIMI's independent host for the public MusicFree song/lyric plugin interface.
// Native code supplies a single restricted request broker.
// There are no browser cookies, DOM, Java reflection, file or account bridges.
(function () {
    "use strict";
    const input = JSON.parse(globalThis.__input);
    const requestLimit = 6;
    let used = 0;
    const request = (...args) => {
        if (++used > requestLimit) throw new Error('Request budget exceeded');
        return globalThis.__request(...args);
    };
    // This narrow adapter deliberately has no cookie jar, header forwarding,
    // device file access or regular browser session. The native broker checks
    // the method, selected sites, byte limits and the saved permission again.
    const encode = value => encodeURIComponent(String(value));
    const qs = {
        stringify(values) {
            if (typeof values === 'string') return values;
            const list = [];
            for (const [key, raw] of Object.entries(values || {})) {
                if (raw == null) continue;
                for (const v of Array.isArray(raw) ? raw : [raw]) {
                    list.push(encode(key) + '=' + encode(v));
                }
            }
            return list.join('&');
        },
        parse(text) {
            const result = Object.create(null);
            for (const fragment of String(text).replace(/^\?/, '').split('&')) {
                if (!fragment) continue;
                const parts = fragment.replace(/\+/g, ' ').split('=');
                result[decodeURIComponent(parts.shift())] = decodeURIComponent(parts.join('='));
            }
            return result;
        }
    };
    const entities = { amp: '&', apos: "'", quot: '"', lt: '<', gt: '>', nbsp:'\u00a0' };
    const he = {
        decode(s) {
            return String(s).replace(/&(#x[0-9a-f]+|#[0-9]+|amp|apos|quot|lt|gt|nbsp);/ig, (raw, entity) => {
                const name = entity.toLowerCase();
                if (name[0] !== '#') return entities[name];
                const value = name[1] === 'x' ? parseInt(name.slice(2),16) : Number(name.slice(1));
                return value > 0 && value <= 0x10ffff && (value < 0xd800 || value > 0xdfff)
                    ? String.fromCodePoint(value) : raw;
            });
        },
        encode(s) {
            return String(s).replace(/[&<>"']/g, c => '&#' + c.codePointAt(0) + ';');
        }
    };
    function http(defaults = {}) {
        const client = async (target, options) => {
            const supplied = typeof target === 'string' ? { ...options, url: target } : target;
            const config = { ...defaults, ...supplied };
            const method = String(config.method || 'GET').toUpperCase();
            if (method !== 'GET' && method !== 'POST') throw new Error('Unsupported method');
            let url = String(config.url || '');
            if (config.baseURL && !/^https:\/\//i.test(url)) {
                url = String(config.baseURL).replace(/\/+$/,'') + '/' + url.replace(/^\/+/,'');
            }
            if (!/^https:\/\//i.test(url)) throw new Error('HTTPS is required');
            const query = qs.stringify(config.params || {});
            if (query) url += (url.includes('?') ? '&' : '?') + query;
            let reply;
            if (method === 'GET') {
                reply = request(url);
            } else {
                const headers = config.headers || {};
                const type = String(headers['Content-Type'] || headers['content-type'] || '').toLowerCase();
                const form = type.includes('application/x-www-form-urlencoded') ||
                    (!type && typeof config.data === 'string');
                const body = form ? qs.stringify(config.data) : typeof config.data === 'string' ?
                    config.data : JSON.stringify(config.data == null ? {} : config.data);
                const mime = form ? 'application/x-www-form-urlencoded' : 'application/json';
                reply = request(url, body, mime);
            }
            if (typeof reply !== 'string') throw new Error('Request unavailable');
            let data = reply;
            if (config.responseType !== 'text') {
                try { data = JSON.parse(reply); } catch (_) {}
            }
            return { data, status: 200, headers: {} };
        };
        client.default = client;
        client.get = (url, options) => client({ ...options, method: 'GET', url });
        client.post = (url, data, options) => client({ ...options, method: 'POST', url, data });
        client.request = client;
        client.create = options => http({ ...defaults, ...options });
        client.defaults = defaults;
        return client;
    }
    const axios = http();
    const fetchText = async (url,options={}) => {
        const response = await axios.request({url,method:options.method,data:options.body,
            headers:options.headers,responseType:'text'});
        return { ok:true, status:200, text:async()=>response.data, json:async()=>JSON.parse(response.data) };
    };
    const module = {exports: {}};
    const require = name => {
        if (name === 'axios') return axios;
        if (name === 'qs' || name === 'querystring') return qs;
        if (name === 'he') return he;
        throw new Error('Unsupported dependency');
    };
    const silent = () => {};
    const console = Object.freeze({log: silent, warn: silent, info: silent, error: silent, debug: silent});
    const finish = value => {
        const json = JSON.stringify(value);
        globalThis.__answer = typeof json === 'string' && json.length <= 120000 ? json : '{"error":"size"}';
    };
    function restricted(row) {
        return !row || row.freeTrialInfo != null || row.previewOnly || row.isPreview ||
            row.isTrial || row.is_stream_gated || row.is_streamable === false;
    }
    // Search and URL resolution share six broker requests. Rank the first
    // page before spending them. Never change the recording IDs, credits or
    // playback rights, and leave unrelated results in provider order.
    const versions = [
        /现场版?|現場版?|演唱会|演唱會|ライブ|\blive\b/g,
        /翻唱版?|カバー|\bcover\b/g,
        /伴奏版?|纯音乐|純音樂|カラオケ|\b(?:instrumental|karaoke)\b/g,
        /混音版?|重混版?|\b(?:remix|mix)\b/g,
        /小样|小樣|\bdemo\b/g,
        /清唱|不插电|不插電|\b(?:acoustic|unplugged)\b/g,
    ];
    function parts(value) {
        let text = typeof value === 'string' ? value.slice(0,240)
            .replace(/[！-～]/g, c => String.fromCharCode(c.charCodeAt(0)-0xfee0)).toLowerCase() : '';
        let edition = 0;
        versions.forEach((pattern,i) => {
            const base = text.replace(pattern,' ');
            if (base !== text) edition |= 1 << i;
            text = base;
        });
        const terms = text.split(/[\s\u200b《》「」【】()\[\]‘’“”"':,、.·\/—–-]+/).filter(Boolean);
        return {key:terms.join(''),terms,edition};
    }
    function prioritize(items, query) {
        const wanted = parts(query);
        if (!wanted.key && !wanted.edition) return items;
        function rank(item) {
            const title = parts(item.title), artist = parts(item.artist).key;
            const exact = title.key === wanted.key || title.key + artist === wanted.key ||
                artist + title.key === wanted.key;
            const name = exact ? 0 : artist === wanted.key ? 1 : 2;
            if (!exact && !wanted.terms.every(term => title.key.includes(term) || artist.includes(term))) return 20;
            const edition = title.edition | parts(item.album).edition;
            const version = edition === wanted.edition ? 0 :
                (edition & wanted.edition) === wanted.edition ? 1 : 2;
            return name*3 + version;
        }
        return items.map((item,i)=>({item,i,rank:rank(item)}))
            .sort((a,b)=>a.rank-b.rank || a.i-b.i).map(entry=>entry.item);
    }
    async function resolveTrack(plugin,item) {
        if (restricted(item)) return null;
        const source = typeof plugin.getMediaSource === 'function' ?
            await plugin.getMediaSource(item,'standard') : item;
        if (restricted(source)) return null;
        const url = typeof source === 'string' ? source : source.url;
        if (typeof url !== 'string' || url.length > 4096 || !/^https:\/\/[^/?#@\s]+\/[^\s#]+/i.test(url)) return null;
        if (/\.(?:html?|m3u8?|mpd|pls|jpg|jpeg|webp|png|gif|lrc|txt|json|xml)$/i.test(url.split(/[?#]/)[0])) return null;
        return url;
    }
    // MusicFree 1.0.1+ may return only lines, with either a string or
    // timed text fragments in original. Adapt this song's existing reply
    // locally. Never follow the deprecated lrc URL or issue another request.
    function lyricPayload(value) {
        if (restricted(value)) return '';
        const safe = s => typeof s === 'string' && s.length < 75000 && s.trim() &&
            !/\x00|^\s*(?:<!doctype|<html|(?:https?|file|content):\/\/)/i.test(s) ? s : '';
        function timeline(field) {
            if (!Array.isArray(value.lines) || value.lines.length > 5000) return '';
            const out = [];
            let size = 0;
            for (const row of value.lines) {
                if (restricted(row) || !Number.isFinite(row.start) ||
                    row.start < 0 || row.start >= 86400000) continue;
                let text = row[field];
                if (Array.isArray(text)) {
                    if (text.length > 300 || text.some(part => !part ||
                        typeof part.text !== 'string' || part.text.length > 2000)) continue;
                    text = text.map(part => part.text).join('');
                }
                // Text fragments cannot supply a second timestamp, an offset
                // directive, or a second line pretending to be a cue.
                if (!safe(text) || text.length > 2000 ||
                    /[\r\n]|\[\s*(?:offset|\d{1,4}):/i.test(text)) continue;
                const ms = Math.floor(row.start);
                const stamp = '[' + String(Math.floor(ms/60000)).padStart(2,'0') + ':' +
                    String(Math.floor(ms/1000)%60).padStart(2,'0') + '.' +
                    String(ms%1000).padStart(3,'0') + ']';
                size += stamp.length + text.length + 1;
                if (size > 75000) return '';
                out.push(stamp + text);
            }
            return out.join('\n');
        }
        return timeline('original') || safe(value.rawLrc) ||
            timeline('translation') || safe(value.translation) || '';
    }
    async function run() {
        // Source is a separate function argument. Never interpolate names,
        // lyrics, queries or JSON into executable source.
        const factory = Function('module','exports','require','console','fetch',globalThis.__source);
        factory(module,module.exports,require,console,fetchText);
        const plugin = module.exports.default || module.exports;
        if (!plugin || typeof plugin.search !== 'function') return {error:'plugin'};
        if (input.op === 'inspect') return {
            name: String(plugin.platform || '').trim().slice(0, 44),
            lyric: typeof plugin.getLyric === 'function',
            media: typeof plugin.getMediaSource === 'function',
            lyricsOnly: Array.isArray(plugin.supportedSearchType) &&
                plugin.supportedSearchType.includes('lyric') && !plugin.supportedSearchType.includes('music'),
        };
        if (input.op === 'match') {
            if (typeof plugin.getLyric !== 'function') return {lrc:''};
            const normalized = s => String(s || '').toLowerCase().replace(/\s+/g, '');
            const found = await plugin.search(input.title + ' ' + input.artist, 1, 'lyric');
            const rows = found && Array.isArray(found.data) ? found.data : [];
            const best = rows.slice(0, 32).filter(row =>
              !restricted(row) && normalized(row.title) === normalized(input.title) &&
              normalized(row.artist) === normalized(input.artist) &&
              Math.abs(Number(row.duration) - input.seconds) <= 2
            ).sort((a,b) => Math.abs(a.duration-input.seconds) - Math.abs(b.duration-input.seconds))[0];
            if (!best) return {lrc:''};
            const match = await plugin.getLyric({...best, platform:plugin.platform});
            return {lrc: lyricPayload(match)};
        }
        if (input.op === 'search') {
            const found = await plugin.search(input.query, 1, 'music');
            const rows = found && Array.isArray(found.data) ? found.data : [];
            const data = [];
            let bytes = 0, attempts = 0, errors = 0;
            const candidates = rows.slice(0,40).filter(item=>!restricted(item) && item.title && item.id!=null);
            const resolve = input.playableOnly === true && typeof plugin.getMediaSource === 'function';
            for (const item of resolve ? prioritize(candidates,input.query) : candidates) {
                const row = {...item, platform:plugin.platform};
                // For the JIMI picker, a title/ID alone cannot be tapped.
                // Query only the resolver, never the audio bytes. Keep the
                // existing single-job request and output bounds.
                if (input.playableOnly === true) {
                    if (used >= requestLimit && resolve) {
                        // Discovery spent the entire budget without checking
                        // even one candidate. This is not an empty catalogue.
                        if (!attempts) return {error:'plugin'};
                        break;
                    }
                    let url;
                    attempts++;
                    try { url = await resolveTrack(plugin,row); } catch (_) { errors++; continue; }
                    if (!url) continue;
                    row.url=url;
                }
                const json = JSON.stringify(row);
                if (json.length > 12288 || bytes + json.length > 100000) continue;
                data.push(JSON.parse(json));
                bytes += json.length;
            }
            // Null, trial and gated responses are valid misses. A provider
            // where every attempted resolution threw should expose Retry.
            if (errors && errors === attempts) return {error:'plugin'};
            return {data};
        }
        if (input.op === 'resolve') {
            const url = await resolveTrack(plugin,input.item);
            return url ? {url} : {error:'unavailable'};
        }
        if (input.op === 'lyrics') {
            if (restricted(input.item) || typeof plugin.getLyric !== 'function') return {lrc:''};
            const value = await plugin.getLyric(input.item);
            return {lrc: lyricPayload(value)};
        }
        return {error:'command'};
    }
    run().then(finish).catch(() => finish({error:'unsupported'}));
})();
