// Requires local Playwright + Edge and `python scripts/demo_server.py` (FakeLLM :8001).
// Never targets a hosted URL. Run once against a fresh disposable helper database.
const {chromium}=require('playwright');const fs=require('fs');const path=require('path');
(async()=>{const out=path.resolve(__dirname,'../demo');fs.mkdirSync(path.join(out,'screenshots'),{recursive:true});
const browser=await chromium.launch({executablePath:'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',headless:true});
const context=await browser.newContext({viewport:{width:1440,height:900},recordVideo:{dir:out,size:{width:1440,height:900}}});
await context.addInitScript(()=>document.addEventListener('DOMContentLoaded',()=>{const b=document.createElement('div');b.textContent='SYNTHETIC DEMONSTRATION | Mocked models | Disposable data';b.style.cssText='position:fixed;bottom:4px;left:12px;font:10px system-ui;color:#a1a7b0;z-index:999;pointer-events:none';document.body.append(b)}));
const p=await context.newPage();const video=p.video();const pause=ms=>p.waitForTimeout(ms);
async function click(sel){const el=p.locator(sel);const box=await el.boundingBox();if(box)await p.mouse.move(box.x+box.width/2,box.y+box.height/2,{steps:12});await el.click()}
async function login(email){await p.goto('http://127.0.0.1:8001');if(email){await p.locator('#customerChoice').selectOption(email);await click('#customerLogin')}else await click('#agentLogin');await p.locator('#appShell').waitFor({state:'visible'})}
async function send(text){await p.locator('#customerMessage').fill(text);await pause(700);await click('#sendTicket');await p.waitForFunction(()=>!document.querySelector('#sendTicket').disabled)}
async function logout(){await click('#logoutButton')}
async function shot(name){await p.screenshot({path:path.join(out,'screenshots',name+'.png')})}
try{
await login('a@example.com');await shot('01-customer');await pause(7000);
await click('#examplePrompts button:first-child');await click('#sendTicket');await p.waitForFunction(()=>!document.querySelector('#sendTicket').disabled);await pause(6000);
await click('#newConversation');await p.waitForFunction(()=>!document.querySelector('#chatBody .bubble'));await send('I want a refund.');await pause(5000);await send('A1001');await pause(6000);await shot('02-refund');
await click('#customerContext summary');await pause(5000);await click('#customerContext summary');
await logout();await login('b@example.com');await send('Please refund order A1002');await pause(6000);await shot('03-awaiting-approval');
await logout();await login();await click('[data-view="approvals"]');await p.locator('[data-decision="approve"]').waitFor();await pause(6000);await shot('04-agent-approval');await click('[data-decision="approve"]');await pause(2000);await click('#confirmApproval');await p.locator('#view-ticket.active').waitFor();await pause(3000);
await logout();await login('b@example.com');await p.waitForFunction(()=>document.querySelector('#chatBody').innerText.includes('5,999'));await shot('05-confirmation');await pause(7000);
await logout();await login();await click('[data-view="analytics"]');await p.locator('#needs_infoBar').waitFor({state:'attached'});await shot('06-analytics');await pause(7000);
}finally{await context.close();await video.saveAs(path.join(out,'northstar-synthetic-walkthrough.webm'));await browser.close()}
console.log('Saved demo/northstar-synthetic-walkthrough.webm');
})().catch(e=>{console.error(e);process.exitCode=1});
