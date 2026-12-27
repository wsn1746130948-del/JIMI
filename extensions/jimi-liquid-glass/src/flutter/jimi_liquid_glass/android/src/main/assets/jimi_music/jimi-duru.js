// JIMI's MusicFree-compatible catalogue. Only artist-released, original CC0
// works. Official project: github.com/uncle-sheepsky/duru-ai-cc0-bgm
// Names are Chinese display translations. Use the slug as the stable song ID.
const ROOT = 'https://raw.githubusercontent.com/uncle-sheepsky/duru-ai-cc0-bgm/21f08fd3e3e63454e6993666ae48a45ab7db60cc/mp3/';
const songs = [
    ["duru-rondo","回旋曲",64],
    ["duru-roomscene-lofi","房间电台",104],
    ["duru-arcade-vibe","街机节拍",62],
    ["hyak-ep1-rhythm","律动游戏",160],
    ["hyak-ep3-suika","水果拼图",160],
    ["hyak-ep4-blackhole","黑洞",158],
    ["hyak-ep5-2048","数字方块",160],
    ["hyak-ep6-galaxy","星系相遇",160],
    ["hyak-ep7-danmaku","星海弹幕",160],
    ["duru-ai-ep2-music","代码里的歌",120],
    ["duru-zoneout-01-melty-afternoon","融化的午后",106],
    ["duru-zoneout-02-nosebubble-polka","泡泡波尔卡",136],
    ["duru-zoneout-03-mismatched-socks-march","不成对的袜子",229],
    ["duru-zoneout-04-pillow-waltz","枕头圆舞曲",234],
    ["duru-zoneout-05-droopy-socks-blues","松垮的蓝调",223],
    ["duru-zoneout-06-sleepy-bossa","慵懒波萨",209],
    ["duru-zoneout-07-blanket-habanera","毛毯哈巴涅拉",217],
    ["duru-zoneout-08-tummyrumble-calypso","肚皮卡利普索",257],
    ["duru-zoneout-09-tossandturn-ska","辗转难眠",215],
    ["duru-zoneout-10-five-beats-on-a-cloud","云朵上的五拍",255],
    ["duru-zoneout-11-warm-milk-nocturne","温牛奶夜曲",228],
    ["duru-zoneout-12-hophop-slip-jig","跳跃小步舞",260],
    ["duru-zoneout-13-crumbly-charleston","面包屑舞曲",192],
    ["duru-zoneout-14-yawning-minuet","哈欠小步舞",262],
    ["duru-zoneout-15-snail-march","蜗牛进行曲",273],
    ["duru-zoneout-16-shootingstar-whistle","流星口哨",280],
];
function detail([id,title,duration]) {
    return {id,title,artist:'DURU-AI',duration,album:id.includes('zoneout')?'放空时刻':'像素与节拍',
        url:ROOT+id+'.mp3'};
}
const catalogue=songs.map(detail);
const albums=['像素与节拍','放空时刻'].map((title,index)=>({
    id:'duru-'+index,title,artist:'DURU-AI',worksNum:catalogue.filter(row=>row.album===title).length,
}));
// MusicFree renamed its Sheet API to Playlist. Both entry points are
// projections of the same catalogue and require no additional requests.
async function tags() {
    return {pinned:[{id:'all',title:'全部'}],data:[]};
}
async function collections(tag,page=1) {
    return {isEnd:true,data:page>1?[]:albums};
}
function entries(item,page) {
    const album=albums.find(row=>row.id===item.id);
    return {isEnd:true,musicList:album && !(page>1)?catalogue.filter(row=>row.album===album.title):[]};
}
module.exports = {
    platform: 'DURU 独立配乐',
    author: 'JIMI',
    version: '1.0.1',
    description:'26 首 DURU-AI 原创 CC0 配乐。可搜索中文歌名、英文名或在推荐歌单浏览。',
    supportedSearchType:['music'],
    getRecommendPlaylistTags:tags,
    getRecommendSheetTags:tags,
    getRecommendPlaylistsByTag:collections,
    getRecommendSheetsByTag:collections,
    async getPlaylistInfo(item,page) { return entries(item,page); },
    async getMusicSheetInfo(item,page) { return entries(item,page); },
    async search(query, page, type) {
        if (page > 1 || (type && type !== 'music')) return {isEnd:true,data:[]};
        const terms=String(query||'').toLowerCase().trim().split(/\s+/);
        const data=catalogue.filter(item=>{
            const value=[item.title,item.artist,item.album,item.id,item.id.replace(/-/g,' '),
                item.id.includes('zoneout')?'舒缓 睡眠 放松':'像素 游戏','音乐 纯音乐']
                .join(' ').toLowerCase();
            return terms.every(term=>value.includes(term));
        });
        return {isEnd:true,data};
    },
    async getMediaSource(item) {
        const match=songs.find(row=>row[0]===item.id);
        return match ? {url:detail(match).url} : null;
    },
    async getLyric() { return null; },
};
