// JIMI's restricted adapter for user-authorized LX custom sources.
// Protocol: https://lxmusic.toside.cn/desktop/custom-source
// A fresh isolated QuickJS context handles one operation. The Android broker
// owns all destination checks and POST grants. No live source ships here.
(function () {
    'use strict';
    const code = globalThis.__source;
    const input = JSON.parse(globalThis.__input);
    const broker = globalThis.__request;
    const events = Object.freeze({request:'request', inited:'inited', updateAlert:'updateAlert'});
    const supported = ['kw','kg','tx','wy','mg','local'];
    const qualities = ['128k','320k','flac','flac24bit'];
    const media = new Map();
    const noop = () => {};
    const fail = () => { throw new Error('Unsupported LX operation'); };
    const isObject = v => v !== null && typeof v === 'object' && !Array.isArray(v);
    let init = false, listener, active = 0, serial = 0, used = 0;
    let answer = '{"error":"unsupported"}';
    const freezeGlobal = (name, value) => Object.defineProperty(globalThis,name,
        {value, configurable:false, writable:false, enumerable:false});

    // Do not expose the raw input, broker or native output to the script.
    // The native side validates every response independently of these guards.
    for (const key of ['__source','__input','__request']) freezeGlobal(key,undefined);
    Object.defineProperty(globalThis,'__answer',{get:()=>answer, configurable:false});

    function scriptInfo() {
        const header = /^\s*(?:\/\*+([\s\S]*?)\*\/|((?:\/\/[^\r\n]*(?:\r?\n|$))+))/.exec(code.slice(0,4096));
        const meta = {name:'LX 自定义源', description:'', version:'', author:'', homepage:'', rawScript:code};
        if (header) {
            for (const line of (header[1] || header[2] || '').split(/\r?\n/)) {
                const m = /^[\s*\/]*@(name|description|version|author|homepage)[ \t]+(.+)$/.exec(line);
                if (!m) continue;
                const value = m[2].replace(/[\x00-\x1f\x7f]/g,' ').trim();
                if (value) meta[m[1]]=value.slice(0,m[1]==='name' ? 44 : 512);
            }
        }
        return Object.freeze(meta);
    }

    // The mobile buffer subset uses bytes, not a Node or a native bridge.
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
    function from(value, format='utf8') {
        if (typeof value!=='string') {
            if (!(Array.isArray(value) || value instanceof Uint8Array || value instanceof ArrayBuffer)) fail();
            if ((value.byteLength || value.length)>262144) fail();
            return new Uint8Array(value);
        }
        if (value.length>262144) fail();
        if (format==='hex') {
            if (value.length%2 || /[^0-9a-f]/i.test(value)) fail();
            const out=new Uint8Array(value.length/2);
            for (let i=0; i<out.length; i++) out[i]=parseInt(value.slice(i*2,i*2+2),16);
            return out;
        }
        if (format==='base64') {
            const text=value.replace(/\s/g,'').replace(/={1,2}$/,'');
            if (text.length%4===1) fail();
            const out=new Uint8Array(Math.floor(text.length*6/8));
            let bits=0, n=0, ptr=0;
            for (const c of text) {
                const digit=alphabet.indexOf(c);
                if (digit<0) fail();
                bits=bits<<6 | digit;
                n+=6;
                if (n>=8) { n-=8; out[ptr++]=bits>>n; }
            }
            return out;
        }
        if (format!=='utf8' && format!=='utf-8') fail();
        const text=encodeURIComponent(value).replace(/%([0-9a-f]{2})/gi,(_,v)=>String.fromCharCode(parseInt(v,16)));
        return Uint8Array.from(text,c=>c.charCodeAt(0));
    }
    function bufToString(value,format='utf8') {
        const data=from(value);
        let text='';
        if (format==='base64') {
            for (let i=0;i<data.length;i+=3) {
                const bits=(data[i]<<16) | (data[i+1]<<8) | data[i+2];
                text+=alphabet[bits>>>18]+alphabet[(bits>>>12)&63]+
                    (i+1<data.length ? alphabet[(bits>>>6)&63] : '=')+(i+2<data.length ? alphabet[bits&63] : '=');
            }
            return text;
        }
        if (format!=='hex' && format!=='utf8' && format!=='utf-8') fail();
        const prefix=format==='hex'?'':'%';
        for (const b of data) text+=prefix+b.toString(16).padStart(2,'0');
        return prefix ? decodeURIComponent(text) : text;
    }

    function valid(url,audio=false) {
        if (typeof url!=='string' || url.length>4096 || /[\s\\#<>"\x00-\x1f\x7f]/.test(url)) return false;
        const parts=/^https:\/\/((?:[a-z0-9-]+\.)+[a-z]{2,63})(?::443)?([/?].*)?$/i.exec(url);
        if (!parts || /(?:\.(?:local|localhost|internal)|^relay\.example\.invalid)$/i.test(parts[1])) return false;
        const path=(parts[2]||'').split('?')[0];
        if (/\.(?:m?js|cjs|apk|zip|wasm)$/i.test(path)) return false;
        return !audio || (parts[2] && parts[2]!=='/' &&
            !/\.(?:html?|m3u8?|mpd|pls|jpg|jpeg|webp|png|gif|lrc|txt|json|xml)$/i.test(path));
    }

    function requestText(url,options) {
        if (!active || input.op==='inspect' || used>=6 || !valid(url) || options.formData!=null ||
            /\.(?:mp3|m4a|flac|wav|ogg|opus|aac|mp4|m3u8|mpd)$/i.test(url.split('?')[0])) fail();
        const method=String(options.method||'GET').toUpperCase();
        let raw;
        if (method==='GET' && options.form==null && options.body==null) {
            used++;
            raw=broker(url);
        } else if (method==='POST' && input.allowPost===true) {
            const form=options.form!=null;
            if (form && (!isObject(options.form) || options.body!=null)) fail();
            const data=form ? Object.entries(options.form).map(([k,v])=>
                encodeURIComponent(k)+'='+encodeURIComponent(String(v))).join('&') :
                typeof options.body==='string' ? options.body : JSON.stringify(options.body ?? {});
            if (data.length>32768 || from(data).length>32768) fail();
            if (!form) JSON.parse(data);
            used++;
            raw=broker(url,data,form?'application/x-www-form-urlencoded':'application/json');
        } else fail();
        if (typeof raw!=='string' || raw.length>230000) fail();
        let body=raw;
        try { body=JSON.parse(raw); } catch (_) {}
        return {statusCode:200,statusMessage:'OK',headers:{},body};
    }

    // Only callbacks and completion of a native job can resolve promises.
    // Cancellation can suppress a queued callback, never interrupt the UI.
    function request(url,options,callback) {
        if (typeof options==='function') { callback=options; options={}; }
        if (typeof callback!=='function') fail();
        const permitted=active;
        let cancelled=false;
        Promise.resolve().then(()=>{
            if (cancelled) return;
            let response;
            try {
                if (!permitted || permitted!==active) fail();
                response=requestText(url,options || {});
            } catch (_) {
                callback(new Error('LX request unavailable'),null,null);
                return;
            }
            callback(null,response,response.body);
        });
        return ()=>{ cancelled=true; };
    }

    function on(name,handler) {
        if (name!==events.request || typeof handler!=='function') fail();
        listener=handler;
        // LX registers immediately, but callers may chain initialization.
        return Promise.resolve();
    }
    async function send(name,info) {
        if (name===events.updateAlert) return false; // No update, URL opener or devtools.
        if (name!==events.inited || init || !isObject(info) || !isObject(info.sources)) fail();
        init=true;
        for (const source of supported) {
            const row=info.sources[source];
            if (!isObject(row) || row.type!=='music' || !Array.isArray(row.actions) ||
                !row.actions.includes('musicUrl')) continue;
            const types=source==='local' ? [] : qualities.filter(t=>Array.isArray(row.qualitys) && row.qualitys.includes(t));
            if (source!=='local' && !types.length) continue;
            media.set(source,{types,lyrics:source==='local' && row.actions.includes('lyric')});
        }
    }

    function blocked(item) {
        return !item || item.freeTrialInfo!=null || item.isTrial || item.isPreview || item.previewOnly ||
            item.is_stream_gated || item.is_streamable===false || item.is_available===false ||
            item.access?.stream===false || item.stream_conditions!=null;
    }

    // Exports can contain local paths, cached playback locations, cookies and
    // unrelated metadata. The script receives the current track's credits and
    // identifiers only, never the whole playlist or a user's real file path.
    function clean(item) {
        const row=item?.musicInfo;
        if (blocked(item) || !isObject(row) || blocked(row) || !media.has(item.source) ||
            (row.source!=null && row.source!==item.source)) return null;
        const source=item.source;
        const musicInfo={source,types:[],_types:{},typeUrl:{}};
        const keep=(obj,key)=>{
            const value=obj[key];
            return typeof value==='number' && Number.isFinite(value) ||
                typeof value==='string' && value.length<=240 && !/[\x00-\x1f\x7f]/.test(value);
        };
        for (const key of ['name','singer','albumName','interval','songmid','songId','albumId',
                'strMediaMid','albumMid','hash','albumAudioId','copyrightId','ext']) {
            if (!keep(row,key)) continue;
            if (!['name','singer','albumName'].includes(key) && /[\\/]|^(?:content|file|https?):/i.test(row[key])) continue;
            musicInfo[key]=row[key];
        }
        // Older LX handlers read a lowercase songid. Only alias a platform
        // identifier already validated by the importer. A local songmid is
        // synthetic, and a TX media MID is not the recording's numeric ID.
        const legacyId=source==='tx' ? musicInfo.songId :
            source==='wy' || source==='kw' ? musicInfo.songmid : undefined;
        if ((typeof legacyId==='string' && /^[a-zA-Z0-9_-]{1,128}$/.test(legacyId)) ||
                (Number.isSafeInteger(legacyId) && legacyId>=0)) musicInfo.songid=legacyId;
        const types=Array.isArray(row.types) ? row.types.slice(0,12) : [];
        for (const type of qualities) {
            const listed=types.find(entry=>(entry?.type || entry)===type);
            const keyed=row._types?.[type];
            if ((listed!=null && blocked(listed)) || (keyed!=null && blocked(keyed))) continue;
            const profile=keyed ?? listed;
            if (!profile) continue;
            const entry={type};
            for (const key of ['hash','size','bitrate']) if (keep(profile,key)) entry[key]=profile[key];
            musicInfo.types.push(entry);
            musicInfo._types[type]=entry;
        }
        if (source!=='local' && (types.length || Object.keys(row._types || {}).length) &&
            !musicInfo.types.length) return null;
        return musicInfo;
    }
    async function resolve(item,lyrics) {
        const musicInfo=clean(item);
        if (!musicInfo || !musicInfo.name) return null;
        const config=media.get(item.source);
        if (lyrics && !config.lyrics) return null;
        const info={musicInfo};
        if (!lyrics) {
            const listed=musicInfo.types;
            const type=config.types.find(t=>!listed.length || listed.some(x=>x.type===t));
            if (item.source!=='local' && !type) return null;
            info.type=type ?? null;
        }
        active=++serial;
        try {
            // A non-arrow handler may access the same restricted API via this.
            const data=await listener.call(globalThis.lx,{source:item.source,action:lyrics?'lyric':'musicUrl',info});
            if (blocked(data)) return null;
            if (lyrics) {
                // Only local sources that declared the lyric action get here.
                // Prefer a real timed original over an untimed copy. Keep
                // translations as a last resort, never as extra lyric rows.
                const cleanLine = text => typeof text === 'string' && text.length<=75000 &&
                    !/\x00|^\s*(?:<!doctype|<html|(?:https?|file|content):\/\/)/i.test(text)
                    ? text.replace(/<\d{1,8},\d{1,8}>/g,'').trim() : '';
                const original=cleanLine(typeof data==='string' ? data : data.lyric) || cleanLine(data.lryic);
                const word=cleanLine(data.lxlyric);
                const timed=/\[\d{1,4}:[0-5]?\d(?:[.:]\d{1,3})?\]/;
                if (!timed.test(original) && timed.test(word)) return word;
                return original || word || cleanLine(data.tlyric) || cleanLine(data.tlryic) || null;
            }
            const url=typeof data==='string'?data:data.url;
            return valid(url,true) ? url : null;
        } finally { active=0; }
    }

    async function run() {
        const metadata=scriptInfo();
        const boot=Function(code);
        // The only program is the local file supplied before this job. Never
        // expose host imports or an evaluator for code downloaded at runtime.
        for (const ctor of [Function, (async()=>{}).constructor, (function*(){}).constructor,
                (async function*(){}).constructor]) {
            Object.defineProperty(ctor.prototype,'constructor',{value:undefined,writable:false,configurable:false});
        }
        freezeGlobal('eval',undefined);
        freezeGlobal('Function',undefined);
        // Avoid hooks into the host's input filtering or JSON serialization.
        // These are per-job QuickJS intrinsics, never app-wide prototypes.
        for (const key of ['Object','Array','String','Number','RegExp','Map','JSON','Promise',
                'Uint8Array','ArrayBuffer','Math','encodeURIComponent','decodeURIComponent','parseInt']) {
            const builtin=globalThis[key];
            if (builtin.prototype) Object.freeze(builtin.prototype);
            freezeGlobal(key,Object.freeze(builtin));
        }
        freezeGlobal('console',Object.freeze({log:noop,warn:noop,info:noop,error:noop,debug:noop}));
        freezeGlobal('lx',Object.freeze({
            env:'mobile',version:'2.0.0',currentScriptInfo:metadata,EVENT_NAMES:events,on,send,request,
            utils:Object.freeze({buffer:Object.freeze({from,bufToString})}),
        }));
        freezeGlobal('window',Object.freeze({lx:globalThis.lx})); // No page or browser APIs.
        await boot();
        if (!init || !listener || !media.size) return {error:'unsupported'};
        // If a handler returns a promise which never settles, even a completed
        // QuickJS job must not report that the installed source is unsupported.
        if (input.op==='resolve' || input.op==='search') answer='{"error":"plugin"}';
        if (input.op==='inspect') return {
            name:metadata.name,lx:true,media:true,lyricsOnly:false,platforms:Array.from(media.keys()),
        };
        if (input.op==='search') {
            const items=Array.isArray(input.items) ? input.items.slice(0,6) : [];
            const data=[];
            let tried=false;
            for (const [index,item] of items.entries()) {
                if (!media.has(item?.source) || blocked(item) || blocked(item.musicInfo)) continue;
                tried=true;
                try {
                    const url=await resolve(item,false);
                    if (url) data.push({index,url});
                } catch (_) {}
            }
            return data.length ? {data} : {error:tried?'plugin':'unsupported'};
        }
        if (input.op==='lyrics') return {lrc:await resolve(input.item,true) || ''};
        if (input.op==='resolve' && media.has(input.item?.source)) {
            const url=await resolve(input.item,false);
            return url ? {url} : {error:'plugin'};
        }
        return {error:'unsupported'};
    }
    run().then(result=>{
        const json=JSON.stringify(result);
        answer=json.length<=120000 ? json : '{"error":"plugin"}';
    }).catch(()=>{ answer=init && media.size ? '{"error":"plugin"}':'{"error":"unsupported"}'; });
})();
