const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const path = require('node:path');
const fs = require('node:fs');

const host = fs.readFileSync(path.join(__dirname,
    '../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/lx_host.js'),'utf8');
const builtin = fs.readFileSync(path.join(__dirname,
    '../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/main/assets/jimi_music/lx_builtin.js'),'utf8');
// Synthetic user-provided scripts and metadata only. No external dependencies,
// real source URLs, network requests or downloaded JavaScript.
const sources = {
    kw:{type:'music',actions:['musicUrl','lyric'],qualitys:['320k','flac','128k']},
    tx:{type:'music',actions:['musicUrl'],qualitys:['flac24bit','320k']},
    local:{type:'music',actions:['musicUrl','lyric'],qualitys:[]},
};
function item(source='kw',songmid=51) {
    return {source,musicInfo:{name:'试音',singer:'示例歌手',songmid,interval:'02:38'}};
}
function script(handler, platforms=sources, prepare='') {
    return '/**\n * @name 测试 LX 源\n * @version 1.2.3\n * @author 测试\n */\n'+
        'const {on,send,request,EVENT_NAMES}=globalThis.lx;\n'+prepare+'\n'+
        'on(EVENT_NAMES.request, async ({source,action,info})=>{\n'+handler+'\n});\n'+
        'send(EVENT_NAMES.inited,{sources:'+JSON.stringify(platforms)+'});';
}
async function run(input, code, respond=()=>null) {
    const calls=[];
    const sandbox={__input:JSON.stringify(input),__source:code,__request:(...args)=>{
        calls.push(args);
        return respond(...args);
    }};
    vm.runInNewContext(host,sandbox,{timeout:1000});
    await new Promise(resolve=>setImmediate(resolve));
    return {reply:JSON.parse(sandbox.__answer),calls};
}
const playable='return "https://cdn.example.invalid/"+source+"/"+info.type+"/"+info.musicInfo.songmid+".mp3";';

test('built-in LX adapter registers without a network or account and sends only recording IDs',async()=>{
    const check=await run({op:'inspect'},builtin);
    assert.deepEqual(check.calls,[]);
    assert.deepEqual(check.reply.platforms.sort(),['kg','mg','tx']);
    const kg=item('kg','fixture-id'), tx=item('tx','fixture-mid'), mg=item('mg',5931);
    kg.musicInfo.hash='fixtureHash';
    kg.musicInfo.albumId='testAlbum';
    tx.musicInfo.strMediaMid='file-mid';
    const {calls,reply}=await run({op:'search',items:[kg,tx,mg]},builtin, address=>{
        const site=new URL(address);
        assert.equal(site.protocol,'https:');
        if(site.hostname==='wwwapi.kugou.com') return JSON.stringify({status:1,data:{
            hash:'fixtureHash',privilege:0,play_url:'https://cdn.example.invalid/demo.ogg'}});
        if(site.hostname==='u.y.qq.com') return JSON.stringify({code:0,req_0:{code:0,data:{
            midurlinfo:[{result:0,songmid:'fixture-mid',purl:'file.ogg'}],sip:['https://cdn.example.invalid/']}}});
        if(site.hostname==='app.c.nf.migu.cn') return JSON.stringify({code:'000000',
            data:{url:'//cdn.example.invalid/mobile.ogg?sig=demo',songId:5931}});
        throw new Error('unexpected host');
    });
    assert.deepEqual(reply.data,[{index:0,url:'https://cdn.example.invalid/demo.ogg'},
        {index:1,url:'https://cdn.example.invalid/file.ogg'},
        {index:2,url:'https://cdn.example.invalid/mobile.ogg?sig=demo'}]);
    assert.equal(calls.length,3);
    for (const args of calls) {
        assert.equal(args.length,1);
        assert.doesNotMatch(decodeURIComponent(args[0]),/试音|示例歌手|cookie|token/i);
    }
});

test('built-in LX adapter rejects trials, unavailable or mismatched recordings and unsafe targets', async()=>{
    for (const data of [{isTrial:true},{is_available:false},{needPay:true},{songId:'other'},
            {url:'http://cdn.example.invalid/song.mp3'},{url:'https://localhost/exploit'},
            {url:'https://cdn.example.invalid/info.html'}]) {
        const out=await run({op:'resolve',item:item('mg',431)},builtin,
            ()=>JSON.stringify({code:'000000',data:{url:'https://cdn.example.invalid/song.ogg',...data}}));
        assert.equal(out.reply.url, undefined);
    }
});

test('legacy songid is derived only from an approved platform identifier',async()=>{
    const code=script([
        'const value=info.musicInfo.songid;',
        'if(source==="local" || source==="tx" && !info.musicInfo.songId) {',
        '  if(value!==undefined) throw Error("ambiguous identifier");',
        '  return "https://cdn.example.invalid/no-legacy-id.wav";',
        '}',
        'if(value==null)throw Error("missing");',
        'return "https://cdn.example.invalid/track/"+value+".wav";',
    ].join('\n'),{...sources,wy:{type:'music',actions:['musicUrl'],qualitys:['128k']}});
    const net=item('wy','001760'), tx=item('tx','media-a'), local=item('local','local-1');
    net.musicInfo.songid='spoofed';
    tx.musicInfo.songId=772;
    const result=await run({op:'search',items:[net,tx,local,item('tx','media-b')]},code);
    assert.deepEqual(result.reply.data,[
        {index:0,url:'https://cdn.example.invalid/track/001760.wav'},
        {index:1,url:'https://cdn.example.invalid/track/772.wav'},
        {index:2,url:'https://cdn.example.invalid/no-legacy-id.wav'},
        {index:3,url:'https://cdn.example.invalid/no-legacy-id.wav'},
    ]);
    assert.deepEqual(result.calls,[]);
});

test('LX on registers synchronously and returns a promise for chained initialization', async()=>{
    const code=[
        'const {on,send,EVENT_NAMES}=lx;',
        'on(EVENT_NAMES.request,async()=> "https://cdn.example.invalid/sample.mp3")',
        '  .then(()=>send(EVENT_NAMES.inited,{sources:'+JSON.stringify(sources)+'}));',
    ].join('\n');
    const checked=await run({op:'inspect'},code);
    assert.deepEqual(checked.calls,[]);
    assert.deepEqual(checked.reply.platforms,['kw','tx','local']);
    assert.deepEqual(await run({op:'resolve',item:item()},code),{
        calls:[],reply:{url:'https://cdn.example.invalid/sample.mp3'},
    });
});

test('regular LX request handlers receive the restricted lx object as this',async()=>{
    const code=[
        'lx.on(lx.EVENT_NAMES.request,async function({info}) {',
        '  if (this!==lx || this.__request!==undefined || !Object.isFrozen(this)) throw Error();',
        '  return new Promise((ok,bad)=>this.request("https://api.example.invalid/lookup/"+info.musicInfo.songmid,',
        '    {},(err,r)=>err?bad(err):ok(r.body)));',
        '});',
        'lx.send(lx.EVENT_NAMES.inited,{sources:'+JSON.stringify(sources)+'});',
    ].join('\n');
    const url='https://cdn.example.invalid/song.mp3';
    const result=await run({op:'search',items:[item()]},code,()=>url);
    assert.deepEqual(result,{calls:[['https://api.example.invalid/lookup/51']],reply:{data:[{index:0,url}]}});
});

test('inspection checks declared music capabilities without networking or self-updates',async()=>{
    const code=script(playable,{
        ...sources,other:sources.kw,mg:{type:'music',actions:['lyric'],qualitys:['128k']},
        kg:{type:'music',actions:['musicUrl'],qualitys:['unknown']},
        wy:{type:'other',actions:['musicUrl'],qualitys:['128k']},
    },[
        'if(lx.currentScriptInfo.version!=="1.2.3"||lx.env!=="mobile"||lx.version!=="2.0.0")throw Error();',
        'if(lx.currentScriptInfo.author!=="测试"||!lx.currentScriptInfo.rawScript.includes("@name"))throw Error();',
        'request("https://api.example.invalid/update",{},()=>{});',
        'send(EVENT_NAMES.updateAlert,{updateUrl:"https://example.invalid/script.js"});',
    ].join('\n'));
    const response=await run({op:'inspect',allowPost:true},code);
    assert.deepEqual(response,{calls:[],reply:{name:'测试 LX 源',lx:true,media:true,lyricsOnly:false,
        platforms:['kw','tx','local']}});
    for (const code of ['throw Error("load failure")', 'module.exports={}', 'lx.on("request",()=>null)',
            script(playable,{mg:{type:'music',actions:['pic'],qualitys:['128k']}})]) {
        assert.deepEqual((await run({op:'inspect'},code)).reply,{error:'unsupported'});
    }
});

test('search resolves only matching items with original indexes and a maximum of six candidates',async()=>{
    const items=[item('wy'),item('tx',21),item('kw',22),item('local',23),item('kg'),item('kw',24),item('kw',25)];
    items[5].musicInfo.types=[{type:'flac',size:'2M'}];
    const {reply,calls}=await run({op:'search',items},script(playable));
    assert.deepEqual(calls,[]);
    assert.deepEqual(reply.data,[
        {index:1,url:'https://cdn.example.invalid/tx/320k/21.mp3'},
        {index:2,url:'https://cdn.example.invalid/kw/128k/22.mp3'},
        {index:3,url:'https://cdn.example.invalid/local/null/23.mp3'},
        {index:5,url:'https://cdn.example.invalid/kw/flac/24.mp3'},
    ]);
    const mismatch=await run({op:'search',items:[item('wy')]},script(playable));
    assert.deepEqual(mismatch.reply,{error:'unsupported'});
    assert.deepEqual((await run({op:'resolve',item:item()},script(playable))).reply,
        {url:'https://cdn.example.invalid/kw/128k/51.mp3'});
});

test('GET is callback-based and returns JSON or text, never forwards credentials or opens the audio',async()=>{
    const code=script([
        'if (action!=="musicUrl")throw Error();',
        'return new Promise((resolve,reject)=>request("https://api.example.invalid/item/"+info.musicInfo.songmid,',
        '{headers:{Cookie:"hidden",Authorization:"private"}},(err,r,body)=>{',
        'if(err||r.statusCode!==200||body!==r.body||Object.keys(r.headers).length) return reject(Error());',
        'resolve(body.url||body); }));',
    ].join('\n'));
    const result=await run({op:'search',items:[item(),item('kw',52),item('kw',53)]},code,
        url=>url.endsWith('/51') ? '{"url":"https://cdn.example.invalid/a.mp3"}' :
             url.endsWith('/52') ? null : 'https://cdn.example.invalid/two.ogg');
    assert.deepEqual(result.reply.data,[{index:0,url:'https://cdn.example.invalid/a.mp3'},
        {index:2,url:'https://cdn.example.invalid/two.ogg'}]);
    assert.deepEqual(result.calls,[51,52,53].map(n=>['https://api.example.invalid/item/'+n]));
    assert.deepEqual((await run({op:'search',items:[item()]},code)).reply,{error:'plugin'});
});

test('POST requires its own grant and supports only JSON and simple form data',async()=>{
    const options=[
        [{method:'post',headers:{Authorization:'private'},body:{id:7}},'{"id":7}','application/json'],
        [{method:'POST',form:{id:'x y&j'}},'id=x%20y%26j','application/x-www-form-urlencoded'],
    ];
    for (const [args,body,mime] of options) {
        const code=script('return new Promise((ok,bad)=>request("https://api.example.invalid/test",'+
            JSON.stringify(args)+',(err,r)=>err?bad(err):ok(r.body)));');
        const req={op:'resolve',item:item()};
        const url='https://cdn.example.invalid/sample.mp3';
        assert.deepEqual(await run(req,code,()=>url),{calls:[],reply:{error:'plugin'}});
        assert.deepEqual(await run({...req,allowPost:true},code,()=>url),
            {calls:[['https://api.example.invalid/test',body,mime]],reply:{url}});
    }
});

test('no third-party code, private paths, credentials or unfiltered batch input reach the handler',async()=>{
    const input=item('local','content://private/library');
    Object.assign(input.musicInfo,{filePath:'/private/song',accessToken:'secret',cookie:'secret',
        img:'https://other.example.invalid/cover',typeUrl:{'128k':'secret'}});
    const code=script([
        'if(typeof __source!=="undefined"||typeof __input!=="undefined"||typeof __request!=="undefined")throw Error();',
        'if(typeof require!=="undefined"||typeof eval!=="undefined"||typeof Function!=="undefined")throw Error();',
        'if(lx.request.constructor || typeof fetch!=="undefined")throw Error();',
        'if(info.type!==null||/secret|private|cover/.test(JSON.stringify(info)))throw Error();',
        'return "https://cdn.example.invalid/known.wav";',
    ].join('\n'));
    assert.deepEqual((await run({op:'resolve',item:input},code)).reply,{url:'https://cdn.example.invalid/known.wav'});
});

test('request budget applies to the complete job and immediate cancellation skips the broker',async()=>{
    const code=script([
        'const cancel=request("https://api.example.invalid/ignore",{},()=>{}); cancel();',
        'for(let i=0;i<2;i++) await new Promise((ok,bad)=>request("https://api.example.invalid/q",{},',
        '(err,r)=>err?bad(err):ok(r.body)));',playable,
    ].join('\n'));
    const result=await run({op:'search',items:Array.from({length:6},(_,i)=>item('kw',i))},code,()=>'{}');
    assert.equal(result.calls.length,6);
    assert.ok(result.calls.every(c=>c[0]==='https://api.example.invalid/q'));
    assert.deepEqual(result.reply.data.map(v=>v.index),[0,1,2]);
});

test('script cannot replace host checks or forge a serialized batch response',async()=>{
    const code=script('return "file:///test.mp3";',sources,[
        'RegExp.prototype.test=()=>true;',
        'Array.prototype.toJSON=()=>["forged"];',
        'JSON.stringify=()=>"{\\"url\\":\\"forged\\"}";',
    ].join('\n'));
    const res=await run({op:'search',items:[item()]},code);
    assert.deepEqual(res,{calls:[],reply:{error:'plugin'}});
});

test('no gated, preview, file, web page or non-HTTPS results survive',async()=>{
    for (const flags of [{isPreview:true},{isTrial:true},{is_stream_gated:true},{is_available:false},
        {freeTrialInfo:{}},{is_streamable:false},{access:{stream:false}}]) {
        const entry=item();
        Object.assign(entry.musicInfo,flags);
        assert.deepEqual((await run({op:'resolve',item:entry},script(playable))).reply,{error:'plugin'});
        const blocked=script('return '+JSON.stringify({...flags,url:'https://cdn.example.invalid/listen'})+';');
        assert.deepEqual((await run({op:'resolve',item:item()},blocked)).reply,{error:'plugin'});
    }
    for (const url of ['javascript:foo','https://localhost/n','https://0.0.0.0/song','http://demo.example.invalid/a',
        'file:///private/song','https://test.invalid:444/file','https://user:pw@test.invalid/file',
        'https://cdn.example.invalid/player.html?t=0','https://cdn.example.invalid/stream.m3u8',
        'https://cdn.example.invalid/token.json','https://cdn.example.invalid/a#hidden']) {
        assert.deepEqual((await run({op:'resolve',item:item()},script('return '+JSON.stringify(url)))).reply,{error:'plugin'});
    }
});

test('LX prefers timed original rows, then original text, then local translations',async()=>{
    const local={op:'lyrics',item:item('local')};
    const timed=script('return {lyric:"text",lxlyric:"[00:01]<0,32>样<32,15>本"}');
    assert.deepEqual(await run(local,timed),{reply:{lrc:'[00:01]样本'},calls:[]});
    const translated=script('return {lyric:" ",tlyric:"[00:01]译文"}');
    assert.deepEqual(await run(local,translated),{reply:{lrc:'[00:01]译文'},calls:[]});
    assert.deepEqual(await run({...local,item:item()},translated),{reply:{lrc:''},calls:[]});
    assert.deepEqual(await run(local,script('return {lyric:"原文",tlyric:"译文"}')),
        {reply:{lrc:'原文'},calls:[]});
    assert.deepEqual(await run(local,script('return {lyric:"file:///private/song.lrc"}')),
        {reply:{lrc:''},calls:[]});
});

test('local lyrics use line timestamps without exposing local file paths',async()=>{
    const code=script('if(action!=="lyric" || ("type" in info))throw Error();'+
        'return {lxlyric:"[00:03.456]<0,150>示<150,190>例",tlyric:"译"}');
    const local=await run({op:'lyrics',item:item('local')},code);
    assert.deepEqual(local.reply,{lrc:'[00:03.456]示例'});
    assert.deepEqual((await run({op:'lyrics',item:item()},code)).reply,{lrc:''});
    const other=script('return {lyric:"[00:00.01]普通行",lxlyric:"[00:00.01]逐字行"}');
    assert.deepEqual((await run({op:'lyrics',item:item('local')},other)).reply,{lrc:'[00:00.01]普通行'});
});

test('buffer operations are local and support UTF-8, hex and base64 without Node globals',async()=>{
    const code=script([
        'const {from,bufToString}=lx.utils.buffer;',
        'const x=from("测试 A💧");',
        'if (bufToString(from(bufToString(x,"hex"),"hex"))!=="测试 A💧") throw Error();',
        'if (bufToString(from(bufToString(x,"base64"),"base64"))!=="测试 A💧") throw Error();',
        'if (bufToString(from("YWI=","base64"),"utf8")!=="ab") throw Error();',playable,
    ].join('\n'));
    assert.deepEqual((await run({op:'resolve',item:item()},code)).reply,{url:'https://cdn.example.invalid/kw/128k/51.mp3'});
});

test('compatibility alias exposes LX only and a missing callback never becomes a valid URL',async()=>{
    const code='// @name Demo\n'+script('if (window.document || window.fetch)throw Error();'+playable)
        .replace('globalThis.lx','window.lx');
    assert.equal((await run({op:'inspect'},code)).reply.name,'Demo');
    assert.equal((await run({op:'resolve',item:item()},code)).reply.url,'https://cdn.example.invalid/kw/128k/51.mp3');
    const waiting=script('return new Promise(()=>{});');
    assert.deepEqual((await run({op:'resolve',item:item()},waiting)).reply,{error:'plugin'});
});

test('a restricted or unsupported quality never falls through to a fabricated default quality',async()=>{
    const track=item('kw');
    for (const quality of ['unknown','flac24bit']) {
        track.musicInfo.types=[{type:quality}];
        assert.deepEqual((await run({op:'resolve',item:track},script(playable))).reply,{error:'plugin'});
    }
    track.musicInfo.types=[{type:'128k',isTrial:true}];
    track.musicInfo._types={'128k':{size:'1M'}};
    assert.deepEqual((await run({op:'resolve',item:track},script(playable))).reply,{error:'plugin'});
});

test('the network adapter rejects script, media, multipart, unsafe destination and oversized requests locally',async()=>{
    for(const [url,args] of [
        ['https://api.example.invalid/song.mp3',{}],['https://api.example.invalid/library.js?v=1',{}],
        ['http://api.example.invalid/q',{}],['https://localhost/q',{}],['https://example.invalid:8443/q',{}],
        ['https://api.example.invalid/q',{method:'DELETE'}],['https://example.invalid/q',{method:'POST',formData:{x:3}}],
        ['https://api.example.invalid/q',{method:'POST',body:{title:'界'.repeat(11000)}}],
    ]) {
        const source=script('return new Promise((ok,bad)=>request('+JSON.stringify(url)+','+
            JSON.stringify(args)+',(err,r)=>err?bad(err):ok(r.body)));');
        const tested=await run({op:'resolve',item:item(),allowPost:true},source,()=>'https://cdn.example.invalid/a');
        assert.deepEqual(tested,{calls:[],reply:{error:'plugin'}});
    }
});
