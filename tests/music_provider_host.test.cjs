const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const host = fs.readFileSync(path.join(__dirname,
    '../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/provider_host.js'), 'utf8');
// The broker is a local stub. Even the bundled catalogue test only checks
// URL resolution, without making a request or downloading music.
const provider = [
    'const axios=require("axios");',
    'module.exports={platform:"合成曲库",supportedSearchType:["music"],',
    'async search(q,page,type){if(type!=="music" || page!==1)throw Error();',
    'const r=await axios.get("https://media.example.invalid/list",{params:{q:q}});return {data:r.data};},',
    'async getMediaSource(song,quality){if(quality!=="standard")throw Error();',
    'return {url:"https://media.example.invalid/test/"+song.id+".wav"};},',
    'async getLyric(){return {rawLrc:"[00:02]测试成功"};}};'
].join('\n');

async function run(input, code = provider, request = () => null) {
    const box = {__input: JSON.stringify(input), __source: code, __request: request};
    vm.runInNewContext(host, box, {timeout: 1000});
    await new Promise(resolve => setImmediate(resolve));
    return JSON.parse(box.__answer);
}

test('the bundled DURU plugin browses, searches and resolves 26 pinned files locally', async () => {
    const code = fs.readFileSync(path.join(__dirname,
        '../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/jimi-duru.js'), 'utf8');
    const calls=[];
    const job = input => run(input,code,(...args)=>{calls.push(args);return null;});
    const meta = await job({op:'inspect'});
    assert.equal(meta.name,'DURU 独立配乐');
    assert.ok(meta.media && !meta.lyricsOnly);
    const {data} = await job({op:'search',query:''});
    assert.equal(data.length,26);
    assert.equal(new Set(data.map(row=>row.id)).size,26);
    assert.equal(new Set(data.map(row=>row.url)).size,26);
    assert.equal((await job({op:'search',query:'星系'})).data[0].title,'星系相遇');
    assert.equal((await job({op:'search',query:'durU polKa'})).data[0].title,'泡泡波尔卡');
    assert.equal((await job({op:'search',query:'放空时刻'})).data.length,16);
    assert.deepEqual(await job({op:'search',query:'不存在的条目'}),{data:[]});
    for(const row of data) {
        assert.match(row.id,/^[a-z0-9-]+$/);
        assert.ok(row.duration > 60 && row.duration < 300);
        assert.equal(row.url, 'https://raw.githubusercontent.com/uncle-sheepsky/duru-ai-cc0-bgm/'+
            '21f08fd3e3e63454e6993666ae48a45ab7db60cc/mp3/'+row.id+'.mp3');
        assert.deepEqual(await job({op:'resolve',item:{...row,url:'https://other.invalid/song'}}),{url:row.url});
    }
    assert.deepEqual(await job({op:'resolve',item:{id:'../other'}}),{error:'unavailable'});
    assert.deepEqual(await job({op:'lyrics',item:data[0]}),{lrc:''});
    assert.deepEqual(calls,[]);
});

test('DURU MusicFree playlists work for both API names and match the standalone M3U', async () => {
    // This is the fixed local source we maintain, not an imported plugin.
    const plugin = require('../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/jimi-duru.js');
    const lines = fs.readFileSync(path.join(__dirname,
        '../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/DURU-CC0.m3u'),'utf8')
        .trim().split(/\r?\n/).filter(line=>!line.startsWith('# '));
    const all = (await plugin.search('',1,'music')).data;
    assert.deepEqual(lines,['#EXTM3U',...all.flatMap(row=>
        ['#EXTINF:'+row.duration+','+row.artist+' - '+row.title,row.url])]);
    for(const [tags,sheets,info] of [
        ['getRecommendSheetTags','getRecommendSheetsByTag','getMusicSheetInfo'],
        ['getRecommendPlaylistTags','getRecommendPlaylistsByTag','getPlaylistInfo']]) {
        const selected=(await plugin[tags]()).pinned[0];
        const groups=(await plugin[sheets](selected,1)).data;
        assert.deepEqual(groups.map(item=>item.worksNum),[10,16]);
        const songs=[];
        for(const item of groups) {
            songs.push(...(await plugin[info](item,1)).musicList);
            assert.deepEqual((await plugin[info](item,2)).musicList,[]);
        }
        assert.deepEqual(songs,all);
        assert.deepEqual((await plugin[sheets](selected,2)).data,[]);
    }
});

test('inspect/search/resolve/lyric use fresh contexts and do not send application metadata', async () => {
    const meta = await run({op:'inspect'});
    assert.equal(meta.name, '合成曲库');
    assert.ok(meta.lyric && meta.media);
    const urls = [];
    const query = '海边 & 晴日 ";throw 1; //';
    const results = await run({op:'search',query}, provider, url => {
        urls.push(url);
        return JSON.stringify([{id:7,title:'测试',artist:'录音室'}, null, {id:1}]);
    });
    assert.deepEqual(urls, ['https://media.example.invalid/list?q='+encodeURIComponent(query)]);
    assert.deepEqual(results.data, [{id:7,title:'测试',artist:'录音室',platform:'合成曲库'}]);
    assert.deepEqual(await run({op:'resolve',item:results.data[0]}),{url:'https://media.example.invalid/test/7.wav'});
    assert.deepEqual(await run({op:'lyrics',item:results.data[0]}),{lrc:'[00:02]测试成功'});
});

test('incompatible modules, missing streams and denied hosts cannot become playable rows', async () => {
    assert.equal((await run({op:'inspect'}, 'module.exports=require("fs");')).error,'unsupported');
    assert.equal((await run({op:'search',query:'test'})).error,'unsupported');
    assert.equal((await run({op:'resolve',item:{}}, 'module.exports={search(){}};')).error,'unavailable');
    assert.equal((await run({op:'delete'})).error,'command');
});

test('preview, trial and gated flags are enforced at search and at URL resolution',async()=>{
    for(const flags of [{freeTrialInfo:{start:0,end:30}},{previewOnly:true},{isPreview:true},
            {isTrial:true},{is_streamable:false},{is_stream_gated:true}]) {
        const record=JSON.stringify({...flags,title:'测试录音',artist:'测试员',id:1,url:'https://audio.example.invalid/file'});
        const code='const entry='+record+';module.exports={search(){return {data:[entry]}},getMediaSource(){return entry}};';
        assert.deepEqual(await run({op:'search',query:'测试录音'},code),{data:[]});
        assert.deepEqual(await run({op:'resolve',item:{id:1}},code),{error:'unavailable'});
    }
});

test('picker lists only resolved audio and never fetches media to probe it',async()=>{
    const source=[
        'module.exports={platform:"fixture",search(){return {data:[1,2,3,4,5,6,7,8,9].map(id=>({id,title:"s"+id}))}},',
        'async getMediaSource(song){switch(song.id){',
        'case 1:return null;case 2:throw Error("not available");case 3:return {url:"https://m.invalid/sample",isPreview:true};',
        'case 4:return {url:"http://m.invalid/plain"};case 5:return "https://m.invalid/landing.html?ref=1";',
        'case 6:return "https://m.invalid/clip.m3u8";case 7:return "https://m.invalid/poster.jpg";',
        'case 8:return "https://m.invalid/music.mp3";default:return {url:"https://m.invalid/audio?id=9"};}}};',
    ].join('\n');
    const calls=[];
    const out=await run({op:'search',query:'s',playableOnly:true},source,(url)=>calls.push(url));
    assert.deepEqual(out.data.map(x=>x.id),[8,9]);
    assert.deepEqual(calls,[]);
    const metadataOnly='module.exports={search:()=>({data:[{id:1,title:"sample"}]})}';
    assert.deepEqual(await run({op:'search',query:'s',playableOnly:true},metadataOnly),{data:[]});
});

test('search-time resolution has one bounded request budget per provider',async()=>{
    const code='const api=require("axios"); module.exports={async search(){return {data:Array.from({length:32},(_,id)=>({id,title:"x"}))}},'+
      'async getMediaSource(row){await api.get("https://api.example.invalid/"+row.id);return "https://music.example.invalid/"+row.id}}';
    const calls=[];
    const result=await run({op:'search',query:'x',playableOnly:true},code,url=>{calls.push(url);return '{}'});
    assert.equal(calls.length,6);
    assert.equal(result.data.length,6);
});

// One request for discovery, one per resolution. The desired recording is
// beyond the first five results in the original response.
async function picker(query, rows, options={}) {
    const calls=[];
    const code=[
        'const api=require("axios"); module.exports={',
        'async search(){return {data:(await api.get("https://api.example.invalid/list")).data}},',
        'async getMediaSource(row){await api.get("https://api.example.invalid/check/"+row.id);',
        'return {url:"https://media.example.invalid/"+row.id+".mp3"}}};',
    ].join('\n');
    const result=await run({op:'search',query,playableOnly:true},code,url=>{
        const id=url.split('/').pop();
        calls.push(id);
        assert.ok(url.startsWith('https://api.example.invalid/'));
        if(id==='list')return JSON.stringify(rows);
        return options.fail?.includes(id) ? null : '{}';
    });
    return {calls,result};
}

test('reserve the first resolution for the title and artist before spending the network budget',async()=>{
    const track={title:'风车测试曲',artist:'示例歌手'};
    const rows=[
        {...track,id:1,title:'风车测试曲 (Live)'},
        {...track,id:2,title:'风车测试曲（伴奏版）'},
        {...track,id:3,album:'精选演唱会'},
        {...track,id:4,artist:'别的歌手'},
        {...track,id:5,title:'风车测试曲 Remix'},
        {...track,id:6,isTrial:true},
        {...track,id:7},
        {...track,id:8},
    ];
    for(const query of ['示例歌手《风车测试曲》','风车测试曲 — 示例歌手','示例歌手风车测试曲']) {
        const {calls,result}=await picker(query,rows);
        assert.deepEqual(calls.slice(0,3),['list','7','8']);
        assert.equal(calls.length,6);
        assert.ok(!calls.includes('6'));
        assert.equal(result.data[0].id,7);
        assert.equal(result.data[0].artist,track.artist);
    }
});

test('explicit versions win for the matching song and ties keep the provider order',async()=>{
    const track={title:'窗前样本',artist:'测试作者'};
    const rows=[
        {...track,id:1,title:'无关曲目 Live'},
        {...track,id:2},
        {...track,id:3,album:'伴奏版'},
        {...track,id:4,title:'窗前样本 (Remix)'},
        {...track,id:5,title:'窗前样本 (Demo)'},
        {...track,id:6,title:'窗前样本（翻唱版）'},
        {...track,id:7,title:'窗前样本 (Live)'},
    ];
    for (const [query,want] of [['窗前样本',2],['窗前样本 翻唱',6],
            ['测试作者 窗前样本 现场版',7],['窗前样本（Ｌｉｖｅ）',7],['窗前样本 伴奏',3]]) {
        const {calls,result}=await picker(query,rows);
        assert.equal(calls[1],String(want),query);
        assert.equal(result.data[0].id,want,query);
    }
    const unknown=await picker('完全无关',rows);
    assert.deepEqual(unknown.calls,['list','1','2','3','4','5']);
    // Missing artist credits cannot outrank an explicitly requested edition.
    const live=await picker('窗前样本 现场',[{id:9,title:'窗前样本'},rows[6]]);
    assert.equal(live.calls[1],'7');
    const studio=await picker('窗前样本',[{id:9,title:'窗前样本 (Cover)'},rows[1]]);
    assert.equal(studio.calls[1],'2');
});

test('a broken resolver is retryable, but empty and restricted catalogues stay empty',async()=>{
    const rows=[{id:1,title:'模拟歌曲'},{id:2,title:'模拟歌曲'}];
    const failure=await picker('模拟歌曲',rows,{fail:['1','2']});
    assert.deepEqual(failure.result,{error:'plugin'});
    const partial=await picker('模拟歌曲',rows,{fail:['1']});
    assert.deepEqual(partial.result.data.map(row=>row.id),[2]);
    for (const entries of [[],rows.map(row=>({...row,isPreview:true}))]) {
        const clean=await picker('模拟歌曲',entries);
        assert.deepEqual(clean.result,{data:[]});
        assert.deepEqual(clean.calls,['list']);
    }
    const noStream='module.exports={search(){return {data:[{id:1,title:"样本"}]}},getMediaSource(){return null}}';
    assert.deepEqual(await run({op:'search',query:'样本',playableOnly:true},noStream),{data:[]});
    const busy='const api=require("axios"); module.exports={async search(){'+
        'for(let i=0;i<6;i++) await api.get("https://api.example.invalid/lookup");'+
        'return {data:[{id:1,title:"样本"}]}},getMediaSource(){throw Error()}}';
    const calls=[];
    const exhausted=await run({op:'search',query:'样本',playableOnly:true},busy,url=>{calls.push(url);return '{}'});
    assert.equal(calls.length,6);
    assert.deepEqual(exhausted,{error:'plugin'});
});

test('bad rows are discarded and the host response stays bounded', async () => {
    const script = 'module.exports={platform:"x",search(){return {data:Array.from({length:99},(_,i)=>({id:i,title:i===0?"x".repeat(32768):"模拟"}))}}}';
    const {data} = await run({op:'search',query:'abc'},script);
    assert.equal(data.length,39);
    assert.ok(data.every(row=>row.title==='模拟'));
});

test('MusicFree structured lines work by selected recording ID without extra requests', async () => {
    const code = `module.exports={platform:'fixture',search:async()=>({data:[]}),
        getLyric:async item=>item.id!==52 ? null : {lines:[
            {start:40,original:[{text:'测试'},{text:' A'}],translation:'other'},
            {start:61123,original:'测试乙'}, {start:-1,original:'bad'},
            {start:65000,original:'[00:00]injection'}, {start:68000,original:[null]}
        ],rawLrc:'plain'}};`
    let requests=0;
    const item={op:'lyrics',item:{id:52}};
    const result=await run(item,code,()=>{requests++;return null;});
    assert.deepEqual(result,{lrc:'[00:00.040]测试 A\n[01:01.123]测试乙'});
    assert.equal(requests,0);
    assert.deepEqual(await run({...item,item:{id:53}},code),{lrc:''});
    assert.deepEqual(await run({...item,item:{id:52,isTrial:true}},code),{lrc:''});
});

test('only missing originals use a translation, and lyric URLs never initiate fetches',async()=>{
    const row={title:'样本',artist:'合成',duration:12,id:33};
    const input={op:'match',title:row.title,artist:row.artist,seconds:row.duration};
    const script=data=>'module.exports={platform:"fixture",search:async()=>({data:['+
        JSON.stringify(row)+']}),getLyric:async()=>('+JSON.stringify(data)+')}';
    assert.deepEqual(await run(input,script({translation:'译文'})),{lrc:'译文'});
    assert.deepEqual(await run(input,script({rawLrc:'原文',translation:'译文'})),{lrc:'原文'});
    assert.deepEqual(await run(input,script({lines:[{start:12,original:'原文'}]})),
        {lrc:'[00:00.012]原文'});
    assert.deepEqual(await run(input,script({lrc:'https://fixture.invalid/1.lrc',
        rawLrc:'https://fixture.invalid/2.lrc'})),{lrc:''});
    assert.deepEqual(await run({...input,seconds:15},script({translation:'译文'})),{lrc:''});
});

test('the companion lyric plugin also runs inside the embedded provider host', async () => {
    const code = fs.readFileSync(path.join(__dirname,'../tools/musicfree/jimi-lyrics.js'),'utf8');
    const meta = await run({op:'inspect'},code);
    assert.equal(meta.lyricsOnly,true);
    const requests = [];
    const ticket = {op:'match',title:'测试曲目',artist:'测试员',seconds:47};
    const row = {id:41,trackName:ticket.title,artistName:ticket.artist,duration:47,hasSyncedLyrics:true};
    const reply = url => {
        requests.push(url);
        if (url.includes('/api/v2/search')) return JSON.stringify([ {...row,id:20,duration:90},row]);
        return JSON.stringify({...row,syncedLyrics:'[00:03.40]测试文字'});
    };
    const lyrics = await run(ticket,code,reply);
    assert.equal(lyrics.lrc,'[00:03.40]测试文字');
    assert.equal(requests.length,2);
    assert.equal(requests[1],'https://lrclib.net/api/get/41');
    assert.deepEqual(await run({...ticket,seconds:13},code,reply),{lrc:''});
});

test('large MusicFree module supports create, query strings, HTML entities and POST without app headers', async () => {
    const code = '/*' + '界'.repeat(210000) + '*/' + [
        'const axios=require("axios").default.create({baseURL:"https://api.example.invalid/v1"});',
        'const qs=require("qs"), he=require("he");',
        'module.exports={platform:"fixture",search:async(q)=>{',
        'const res=await axios.post("songs",qs.stringify({q,lang:"中文"}),{headers:{',
        '"Content-Type":"application/x-www-form-urlencoded;charset=UTF-8","Cookie":"must not leave"}});',
        'return {data:[{id:1,title:he.decode(res.data.label)}]};}};',
    ].join('\n');
    const calls=[];
    const answer=await run({op:'search',query:'A&B'},code,(...args)=>{
        calls.push(args);
        return JSON.stringify({label:'A &amp; B &#x4e00;'});
    });
    assert.equal(answer.data[0].title,'A & B 一');
    assert.deepEqual(calls,[['https://api.example.invalid/v1/songs','q=A%26B&lang=%E4%B8%AD%E6%96%87',
        'application/x-www-form-urlencoded']]);
});

test('JSON POST and fetch use only the scoped broker, denial and unsupported verbs fail closed', async () => {
    const code = 'module.exports={platform:"demo",async search(q){const r=await fetch("https://example.invalid/find",'+
        '{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({term:q})});return r.json();}}';
    const req={op:'search',query:'示例'};
    const captured=[];
    const result=await run(req,code,(...args)=>{captured.push(args);return '{"data":[{"id":3,"title":"测试"}]}';});
    assert.equal(result.data[0].title,'测试');
    assert.deepEqual(captured,[['https://example.invalid/find','{"term":"示例"}','application/json']]);
    assert.equal((await run(req,code,()=>null)).error,'unsupported');
    for(const changed of [code.replace('POST','DELETE'),code.replace('https:','http:')]){
        const calls=[];
        assert.equal((await run(req,changed,(...args)=>calls.push(args))).error,'unsupported');
        assert.equal(calls.length,0);
    }
});
