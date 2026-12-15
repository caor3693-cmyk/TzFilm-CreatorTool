// Run from the application directory using node --test tests/refresh_views_test.mjs.
// Simulate local UI requests only. No browser, user profiles or real server.
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { setImmediate as next } from 'node:timers/promises';
import test from 'node:test';
import assert from 'node:assert/strict';
const views = readFileSync('static/platforms.js','utf8');
const world = readFileSync('static/world.js','utf8');
const nodes = new Map();
function node(selector){
  if(!nodes.has(selector)) nodes.set(selector,{dataset:{},classList:{toggle(){}},addEventListener(){},replaceChildren(){},prepend(){}});
  return nodes.get(selector);
}
test('过期评论自动补采，手动和定时刷新携带对应账号，已有任务不提示排队成功', async () => {
  const calls=[], notes=[], events=[], sync=[];
  let tab='overview';
  const fixture={items:[],account:{},total:0,synced_at:Math.floor(Date.now()/1000)};
  const getView=runInNewContext(views+'\ncreatePlatformViews',{
    document:{documentElement:{toggleAttribute(){}}},window:{dispatchEvent(e){events.push(e.type)}}, Event,
    location:{search:'?platform=xiaohongshu'}, URLSearchParams
  });
  const page=getView({$:node, $$:()=>[],store:{get:(k,d)=>d},tab:()=>tab,showTab(){},state:()=>({demo:false}),
    async api(url,body){
      calls.push(url);
      if(url==='/api/opencli/snapshot') return {profile:'douyin',profiles:{xiaohongshu:'fixture'},snapshots:{xiaohongshu:fixture}};
      if(url==='/api/xhs/board') return {profile:'fixture',works:[],running:true,sync:{done:1},
        coverage:{stale:2,sampled:3,published:4,scheduled:1,latest:100},poll:{last_any:fixture.synced_at}};
      if(url.startsWith('/api/opencli?')) return fixture;
      if(url==='/api/xhs/sync') {sync.push({...body});return {running:true,started:false,message:'已有任务，本次没有排队'};}
      throw new Error(url);
    }, toast:msg=>notes.push(msg), fmtTime:String, fmtInt:String});
  page.showPage();
  await next();
  assert(events.includes('xhs-board-ready'));
  assert.match(node('#xhs-coverage').textContent,/3 \/ 4.*1 篇定时.*2 篇已超过/);
  assert.deepEqual(sync,[{profile:'fixture',manual:false,incremental:true}]);
  await page.refreshPage(true);
  assert(calls.some(url=>url.startsWith('/api/opencli?') && url.includes('profile=fixture')));
  assert.deepEqual(sync[1],{profile:'fixture',manual:true,incremental:true});
  await page.refreshPage(false);
  assert.deepEqual(sync[2],sync[0]);
  tab='comments';
  await page.refreshPage(true);
  assert.deepEqual(sync[3],{profile:'fixture',manual:true,incremental:false});
  assert.deepEqual(notes,['已有任务，本次没有排队','已有任务，本次没有排队']);
});

// Exercise the actual loadStream function and the actual state reset from buildBoard.
test('大屏切回抖音后重新请求，旧请求不会锁住新请求', async () => {
  const start=world.indexOf('const CM = '), end=world.indexOf('function drawStream()',start);
  const reset=world.match(/Object\.assign\(CM, [^\n]+?\);/)[0];
  assert(start>0 && end>start && reset);
  const slow = Promise.withResolvers(), newer = Promise.withResolvers();
  let count=0, current={works:[{item_id:'111',polled:1}]};
  const D={state:()=>current,autoWorks:()=>current.works,api:async()=>++count === 1 ? slow.promise : newer.promise};
  const stream=runInNewContext(world.slice(start,end)+'\n({CM, loadStream, reset:()=>{'+reset+'}})',{D,built:true,drawStream(){}});
  const request=stream.loadStream();
  assert.equal(count,1);
  current={platform:'xiaohongshu',stream:[],questions:[]};
  stream.reset();
  await stream.loadStream();
  current={works:[{item_id:'111',polled:2}]};
  stream.reset();
  const fresh=stream.loadStream();
  slow.resolve({comments:[]});
  await request;
  assert(stream.CM.busy);
  assert.equal(stream.CM.polled['111'],undefined);
  newer.resolve({comments:[]});
  await fresh;
  assert.equal(stream.CM.polled['111'],2);
  await stream.loadStream();
  assert.equal(count,2);
  assert.equal(stream.CM.busy,false);
});

test('作品表展示定时、实际增量时长和缺少采样的提示', () => {
  const app = readFileSync('static/app.js', 'utf8');
  const start = app.indexOf('function renderWorksTable()');
  const end = app.indexOf("$('#works-table').addEventListener", start);
  assert(start > 0 && end > start);
  const works = [
    {item_id:'a', scheduled:true, published:1234},
    {item_id:'b', auto:true, published:123, metrics:{play_count:157}, grow:{span:3600,d:2}},
  ];
  const el = {};
  runInNewContext(app.slice(start, end) + '\nrenderWorksTable()', {
    currentWorks:()=>works, $:()=>el, setHTML:(out, html)=>{out.html=html;},
    platformViews:{xhsActive:()=>false}, WORKS_ALL:false, workName:w=>w.item_id,
    signed:n=>'+' + n, spark:()=>'', fmtTime:String, fmtInt:String, esc:String,
    fmtSpan:n=>n/3600 + ' 小时',
  });
  assert.match(el.html,/定时发布 1234/);
  assert.match(el.html,/disabled>未发布/);
  assert.match(el.html,/缺少可比采样/);
  assert.match(el.html,/播放 157/);
  assert.match(el.html,/\+2.*1 小时内/);
});

// Capture the submit handler in the real platform composer. Never send the Blob anywhere.
test('回执不明后必须先核对，再重新确认', async () => {
  const handlers = new Map();
  let attempts = 0, launch, payload;
  const form = {elements:{
    operation:{value:'publish',addEventListener(){}},title:{value:'fixture'},content:{value:'fixture'},
    confirm:{checked:true},images:{files:[{name:'sample.png',size:1}]}
  },addEventListener(type,handler){handlers.set(type,handler)}};
  const compose = {dataset:{compose:'xiaohongshu'},addEventListener(type,fn){launch=fn;}};
  const $ = selector => selector==='#platform-compose' ? form : node(selector);
  node('#platform-profile').value='fixture';
  const getComposer=runInNewContext(views+'\ncreatePlatformViews',{
    document:{},window:{},location:{search:''},URLSearchParams,Blob,TextEncoder
  });
  getComposer({$, $$:sel=>sel==='#view-platforms [data-compose]'?[compose]:[],
    store:{get:(k,d)=>d},showModal(){},
    async api(url,blob){
      assert.equal(url,'/api/opencli/submit');
      attempts++;
      if(attempts===1) throw Object.assign(new Error('模拟回执不明'),{status:502,reason:'receipt_unknown',retryOf:'retry-id'});
      const bytes = await blob.arrayBuffer();
      const length = new DataView(bytes).getUint32(0);
      payload = JSON.parse(new TextDecoder().decode(bytes.slice(4,4+length)));
      return {message:'模拟成功'};
    },safeUrl:()=>false});
  launch();
  const submit=handlers.get('submit');
  await submit({preventDefault(){}});
  assert.equal(node('button[type=submit]').disabled,true);
  assert.equal(form.elements.confirm.checked,false);
  await submit({preventDefault(){}});
  assert.equal(attempts,1);
  assert.equal(node('#platform-verify').hidden,false);
  node('#platform-verify').onclick();
  assert.equal(form.elements.confirm.checked,false);
  form.elements.confirm.checked=true;
  await submit({preventDefault(){}});
  assert.equal(attempts,2);
  assert.equal(payload.retry_of,'retry-id');
  assert.equal(payload.confirmed,true);
});
