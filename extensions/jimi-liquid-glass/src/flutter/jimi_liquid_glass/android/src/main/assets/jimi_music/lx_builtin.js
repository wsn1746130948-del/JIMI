/*!
 * @name JIMI · 洛雪歌单
 * @version 1.1.2-jimi.1
 * Project: https://github.com/lyswhut/lx-music-source
 * Adapted from lyswhut/lx-music-source at 55eb9881dad6ca895505352f3a0a7d1dfa3444e0.
 * Only public HTTPS lookups for IDs from the filtered free catalogue or a selected playlist. No
 * cookie, update code, user token, encrypted private API or custom headers.
 *
 * MIT License
 *
 * Copyright (c) 2018 lyswhut
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
(() => {
    'use strict';
    const {on, send, request, EVENT_NAMES} = globalThis.lx;
    const id = value => {
        if (value == null || !/^[a-zA-Z0-9_-]{1,128}$/.test(String(value))) throw Error('invalid ID');
        return String(value);
    };
    const denied = value => !value || value.isPreview || value.isTrial || value.previewOnly ||
        value.freeTrialInfo != null || value.is_stream_gated || value.is_streamable === false ||
        value.is_available === false || value.access?.stream === false ||
        value.stream_conditions != null || Number(value.fee) > 0 ||
        Number(value.pay) > 0 || Number(value.isVip) > 0 || value.needPay === true;
    const get = url => new Promise((resolve,reject) => {
        request(url, {method:'GET'}, (error,response) => {
            if (error || response?.statusCode !== 200 || denied(response.body)) {
                reject(Error('unavailable'));
            } else {
                resolve(response.body);
            }
        });
    });
    const handlers = {
        async kg(song) {
            const hash = id(song.hash ?? song._types?.['128k']?.hash);
            const album = song.albumId == null ? '' : id(song.albumId);
            const response = await get('https://wwwapi.kugou.com/yy/index.php?r=play/getdata&hash=' +
                hash + '&platid=4&album_id=' + album);
            const row = response.data;
            if (response.status !== 1 || denied(row) || Number(row.privilege) !== 0 ||
                Number(row.pay_type) > 0 || Number(row.price) > 0 ||
                (row.hash && row.hash.toLowerCase() !== hash.toLowerCase())) return null;
            return [row.play_url,row.play_backup_url].find(url => /^https:\/\//i.test(url));
        },
        async tx(song) {
            const mid = id(song.songmid);
            const param = {songmid:[mid],songtype:[0],uin:'0',loginflag:0,platform:'20'};
            if (song.strMediaMid) param.filename = ['M500' + id(song.strMediaMid) + '.mp3'];
            const data = {req_0:{module:'vkey.GetVkeyServer', method:'CgiGetVkey',param},
                loginUin:'0',comm:{uin:'0',format:'json',ct:24,cv:0}};
            const response = await get('https://u.y.qq.com/cgi-bin/musicu.fcg?format=json&data=' +
                encodeURIComponent(JSON.stringify(data)));
            const result = response.req_0;
            const row = result?.data?.midurlinfo?.[0];
            if (response.code !== 0 || result?.code !== 0 || denied(row) || row.result !== 0 ||
                row.songmid && row.songmid !== mid || !row.purl || /^([a-z]+:|\/)/i.test(row.purl)) return null;
            const base = result.data.sip?.find(value => /^https:\/\/[a-z0-9.-]+\/$/i.test(value));
            return base ? base + row.purl : null;
        },
        async mg(song) {
            const response = await get('https://app.c.nf.migu.cn/MIGUM2.0/strategy/listen-url/v2.2' +
                '?netType=01&resourceType=E&songId=' + id(song.songmid) + '&toneFlag=PQ');
            const row = response.data;
            if (denied(row) || (response.code != null && !['000000','0','200'].includes(String(response.code))) ||
                (row.songId != null && String(row.songId) !== String(song.songmid))) return null;
            // Preserve the complete authorized URL, including expiry and signature.
            return row.url?.startsWith('//') ? 'https:' + row.url : row.url;
        },
    };
    on(EVENT_NAMES.request, async ({source,action,info}) => {
        if (action !== 'musicUrl' || info.type !== '128k' || denied(info.musicInfo) ||
            !Object.prototype.hasOwnProperty.call(handlers,source)) throw Error('unsupported');
        const url = await handlers[source](info.musicInfo);
        if (typeof url !== 'string' || !/^https:\/\//i.test(url)) throw Error('unavailable');
        return url;
    });
    const sources = {};
    for (const source of Object.keys(handlers)) {
        sources[source] = {type:'music', actions:['musicUrl'], qualitys:['128k']};
    }
    send(EVENT_NAMES.inited,{status:true,sources});
})();
