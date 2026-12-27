const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../tools/musicfree/jimi-lyrics.js'), 'utf8');
const entry = {id: 34, trackName: '练习录音', artistName: '测试员', albumName: '实验',
    duration: 35, hasSyncedLyrics: true};
function setup(get) {
    const box = { module: {exports: {}}, require(name) {
        assert.equal(name, 'axios');
        return { get };
    }};
    vm.runInNewContext(source, box);
    return box.module.exports;
}

test('only lyric searches use the provider and they request only summary metadata', async () => {
    const calls = [];
    const api = setup(async (url, config) => {
        calls.push([url, config]);
        return {data: [null, entry, {...entry, artistName: '重复'}, {...entry, id: 35, hasSyncedLyrics: false},
            {...entry, id: 37, instrumental: true}]};
    });
    assert.deepEqual(Array.from(api.supportedSearchType), ['lyric']);
    assert.equal(api.getMediaSource, undefined);
    for (const args of [['内容', 1, 'music'], ['', 1, 'lyric'], ['录音', 2, 'lyric']]) {
        assert.equal((await api.search(...args)).data.length, 0);
    }
    const matches = await api.search(' 练习录音 测试员 ', 1, 'lyric');
    assert.equal(calls.length, 1);
    assert.equal(calls[0][0], 'https://lrclib.net/api/v2/search');
    assert.deepEqual({...calls[0][1].params}, {q: '练习录音 测试员'});
    assert.equal(matches.data.length, 1);
    assert.equal(matches.data[0].id, '34');
    assert.equal(matches.data[0].duration, 35);
    assert.equal(matches.isEnd, true);
});

test('rejects path input, wrong performers, wrong durations and plain text', async () => {
    let answer;
    const calls = [];
    const api = setup(async (url) => {
        calls.push(url);
        return {data: answer};
    });
    const song = {id: '34', title: entry.trackName, artist: entry.artistName, duration: 35};
    assert.equal(await api.getLyric({...song, id: '../path'}), null);
    assert.equal(calls.length, 0);
    const content = '[00:02.20]这是测试\n[00:03.40]<00:03.40>第二行';
    for (const partial of [{artistName: '其他人'}, {duration: 90}, {syncedLyrics: '普通文字'}, {id: 88}]) {
        answer = {...entry, syncedLyrics: content, ...partial};
        assert.equal(await api.getLyric(song), null);
    }
    answer = {...entry, syncedLyrics: content};
    assert.equal((await api.getLyric(song)).rawLrc, content.replace('<00:03.40>', ''));
    assert.ok(calls.every(url => url === 'https://lrclib.net/api/get/34'));
});

test('offline errors leave the companion usable', async () => {
    const api = setup(async () => { throw new Error('offline'); });
    assert.equal((await api.search('录音', 1, 'lyric')).data.length, 0);
    assert.equal(await api.getLyric({id: '1', title: '录音', artist: '甲'}), null);
});
