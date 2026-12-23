import { test, expect } from "bun:test";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { startPanel } from "../src/server.ts";
import type { AxElement, Observation } from "../src/contracts.ts";
import type { CliDriver } from "../src/driver.ts";
import { compilePlan, explicitText, sendIntent } from "../src/compile.ts";
import { perceive } from "../src/perceive.ts";
import { parseChats } from "../src/chatTree.ts";
import { secretText, clickForbidden } from "../src/safety.ts";

function element(index: number, role: string, label: string, parent?: number, value?: string): AxElement {
  return { index, role, label, parent, value, depth: 1, token: "t" + index, actions: ["AXPress"] };
}
function inbox(): Observation {
  return {
    window: { app: "Brave Browser", title: "Instagram", pid: 1, windowId: 1 },
    agent: "test", truncated: false, ms: 1,
    markdown: '- [6] AXCheckBox\n  - AXStaticText = "Test Group"\n  - AXStaticText = "ping"',
    elements: [
      element(0, "AXWindow", "Instagram"),
      element(1, "AXTextField", "Address and search bar", 0, "https://www.instagram.com/direct/inbox/"),
      element(2, "AXWebArea", "Instagram", 0),
      element(3, "AXButton", "fixture down arrow icon", 2),
      element(4, "AXButton", "New message", 2),
      element(6, "AXCheckBox", "Test Group ping 1 hour ago", 2),
      element(7, "AXHeading", "Test Group", 2),
      element(8, "AXRow", "", 2),
      element(9, "AXStaticText", "ping", 8),
      element(10, "AXButton", "Reply to message from Guest", 8),
      element(11, "AXTextArea", "Message...", 2, "Message..."),
    ],
  };
}

test("message text ends before submit, with a compiled plan for an open chat", () => {
  const goal = 'In the current chat type exactly: “it’s done!” then press Enter';
  expect(explicitText(goal)).toBe("it’s done!");
  expect(explicitText('Open "Test Group" and type "Hello!" then press Return')).toBe("Hello!");
  expect(explicitText("paste: hello, and then tap Send")).toBe("hello");
  expect(sendIntent(goal)).toBe(true);
  expect(sendIntent("in chat type exactly: never send")).toBe(false);
  expect(compilePlan("Brave Browser", goal, perceive(inbox()).items)?.map(s => s.action)).toEqual(["type", "press_enter"]);
  expect(secretText("password: test")).toBe(true);
  expect(clickForbidden("Pay now", "Pay now")).toBeTruthy();
  expect(clickForbidden("Approve", "Approve")).toBeTruthy();
});

test("native rows require a named conversation and structured message", () => {
  const obs = inbox();
  obs.markdown = "";
  obs.elements = [element(0,"AXWindow","Messages"), element(1,"AXRow","Conversation: Test Group, ping",0),
    element(2,"AXStaticText","Your message, hello, 4:05 AM, Sent",0)];
  for (const app of ["whatsapp","imessage"] as const) {
    const page = parseChats(app, obs);
    expect(page.rows[0].name).toBe("Test Group");
    expect(page.messages[0]).toMatchObject({fromMe:true, text:"hello"});
  }
});

test("panel HTTP with isolated Direct: isolation, replay and uncertain delivery", async () => {
  const home = mkdtempSync(join(tmpdir(), "stage-chats-"));
  let obs = directFixture();
  let writes = 0, presses = 0, locked = false;
  const driver = { medianClickMs: () => 0, fast: {on:false}, counts:{} } as unknown as CliDriver;
  const direct = {
    async inbox() { return obs; },
    async directInput(ref:string, text?:string) {
      if (text !== undefined) {
        expect(ref).toBe("box");
        expect(text).toBe("hi\nthere 👋");
        writes++;
        obs = directFixture(text+"\n");
      } else {
        expect(ref).toBe("send");
        presses++;
        if (presses>1) throw new Error("timeout");
        obs=directFixture("",true);
      }
    }
  };
  const server = startPanel(0,"test",{ driver, direct, locked:async()=>locked, chatDb:join(home,"chat.db"), onstage:()=>({} as never) });
  const post = async (route:string, payload:object) => {
    const r = await fetch("http://127.0.0.1:"+server.port+"/api/"+route,{method:"POST",headers:{"X-Stage-Token":"test"},body:JSON.stringify({app:"instagram", account:"fixture", ...payload})});
    return await r.json() as any;
  };
  try {
    locked = true;
    expect((await post("chats",{})).code).toBe("locked");
    locked = false;
    expect((await post("chats",{account:undefined})).code).toBe("wrong_account");
    const list = await post("chats",{});
    expect(list).toMatchObject({ ok:true, account:"fixture", chats:[{name:"Room", preview:"Guest: hello", unread:false}] });
    const params = {chat:"Room", id:list.chats[0].id};
    const send = {...params, text:"hi\nthere 👋", account:"fixture", clientRunId:"one"};
    const read = await post("chat/read",params);
    expect(read.code).toBeUndefined();
    expect(read.messages[0]).toMatchObject({sender:"Guest", fromMe:false, text:"hello"});
    expect((await post("chat/send",{...send,account:"other"})).code).toBe("wrong_account");
    expect((await post("chat/send",{...send,id:"other"})).code).toBe("no_chat");
    obs = directFixture("existing draft");
    expect((await post("chat/send",send)).code).toBe("text_in_box");
    obs = directFixture();
    expect((await post("chat/send",{...send,text:"Message..."})).sent).toBe(false);
    expect(writes).toBe(0);
    for (let i=0;i<2;i++) expect(await post("chat/send",send)).toMatchObject({ sent:true });
    expect(presses).toBe(1);
    for (let i=0;i<2;i++) expect((await post("chat/send",{...send,clientRunId:"two"})).sent).toBe("unknown");
    expect([writes, presses]).toEqual([2,2]);
  } finally {
    server.stop(true);
    rmSync(home,{recursive:true,force:true});
  }
});

import {directChat, directPage} from "../src/direct.ts";
import type {Snapshot} from "../src/webform.ts";

function directFixture(draft="", sent=false, bubble="hi there 👋"):Snapshot {
  return {page:{url:"https://www.instagram.com/direct/t/123/"},outline:[
    '- button "fixture Down Chevron Icon"', '- button "New message"', '- button "Room Pinned Guest: hello an hour ago"',
    '- statictext "Room"', '- image "Pinned"', '- statictext "Guest: hello"', '- abbr "an hour ago"',
    '- button "Open the details of the chat"', '- heading "Room"', '- article "hello"', '- image "Reply to message from Guest"',
    ...(sent ? [`- article "${bubble}"`,'- image "Reply to message from fixture"']:[]), '- textbox "Message..."'
  ].join("\n"),refs:[{role:"button",name:"Room Pinned Guest: hello an hour ago",ref:"row"},
    {role:"textbox",name:"Message...",value:draft,ref:"box"},...(draft?[{role:"button",name:"Send",ref:"send"}]:[])]};
}

test("Direct uses an exact account and thread, preserves drafts and confirms a new own bubble",async()=>{
  const page=directPage(directFixture(),"fixture");
  expect(page.rows[0].preview).toBe("Guest: hello");
  expect(()=>directPage(directFixture(),"other")).toThrow("wrong_account");
  expect(()=>directPage({...directFixture(),page:{url:"https://example.org/direct/inbox/"}},"fixture")).toThrow("no_app");
  let snap=directFixture("draft");
  const events:string[]=[];
  const run=()=>directChat("send","fixture","Room",page.rows[0].id,10,"hi there 👋",async()=>{},
    ()=>events.push("claim"),()=>events.push("attempt"),()=>events.push("confirmed"),{
      inbox:async()=>snap, directInput:async(ref,text)=>{
        events.push(ref);
        snap=text?directFixture(text+"\n"):directFixture("",true);
      }
    });
  await expect(run()).rejects.toThrow("text_in_box");
  expect(events).toEqual([]);
  snap=directFixture();
  expect(await run()).toEqual({ok:true,sent:true});
  expect(events).toEqual(["claim","box","attempt","send","confirmed"]);
});

import {AgentBrowser} from "../src/webform.ts";
test("Direct reopens a closed browser on demand and reports a login screen", async()=>{
  let launches=0, closed=false, url="";
  const browser=new AgentBrowser({profile:"oni-direct",session:"Direct",noWait:true,findPid:async()=>undefined,
    cua:async(tool,args:any)=>{
      let json:any={status:"ok"};
      if(tool==="browser_prepare"){
        expect(args.profile.name).toBe("oni-direct");
        launches++;
        closed=false;
        url="about:blank";
        json={prepared_pid:42};
      }
      if(tool==="list_windows")json={windows:[{pid:42,window_id:5}]};
      if(tool==="get_browser_state")json=closed?{error:{code:"target_closed"}}:
        args.pid?{target_id:"browser",tabs:[{tab_id:"tab",active:true,url}]}:{page:{url}};
      if(tool==="browser_navigate"){
        expect(args.url).toBe("https://www.instagram.com/direct/inbox/");
        url=launches===1?args.url:"https://www.instagram.com/accounts/login/";
      }
      return {json,raw:"",exit:0,ms:1,cli:tool};
    }});
  expect((await browser.inbox()).page?.url).toEndWith("/direct/inbox/");
  closed=true;
  const login=await browser.inbox();
  expect(launches).toBe(2);
  expect(()=>directPage(login,"fixture")).toThrow("not_signed_in");
  expect(()=>directPage({...directFixture(),refs:[{role:"button",name:"Log in",ref:"login"}]},"fixture")).toThrow("not_signed_in");
});

test("Direct: an emoji drawn as a picture still counts, and a partial draft is preserved",async()=>{
  const send=async(shown:string)=>{
    let snap=directFixture();
    const typed:(string|undefined)[]=[];
    const result=await directChat("send","fixture","Room",undefined,10,"hi there 👋",async()=>{},()=>{},()=>{},()=>{},{
      inbox:async()=>snap, directInput:async(_ref,text)=>{
        typed.push(text);
        snap=text===undefined?directFixture("",true,"hi there"):directFixture(text&&shown);
      }
    }).catch(e=>e.message);
    return {result,typed};
  };
  expect(await send("hi there [image]")).toEqual({result:{ok:true,sent:true},typed:["hi there 👋",undefined]});
  expect(await send("hi there 👎")).toEqual({result:"unreadable",typed:["hi there 👋"]});
  expect(await send("hi")).toEqual({result:"unreadable",typed:["hi there 👋"]});           // ambiguous text remains
  expect(await send("someone else's words")).toEqual({result:"unreadable",typed:["hi there 👋"]}); // not ours: left alone
});

test("Direct: a chat with one person has another button at the top than a group, and reads the same",()=>{
  const group=directFixture("",true);
  const person={...group,outline:group.outline!.replace('- button "Open the details of the chat"','- link "Open the profile page of guest"\n- heading "Room"\n- button "Conversation information"')};
  const [one,many]=[directPage(person,"fixture"),directPage(group,"fixture")];
  expect([one.group,one.people,many.group,many.people]).toEqual([false,["guest"],true,[]]);
  expect({...one,group:true,people:many.people}).toEqual(many);
  expect(directPage(person,"fixture").messages.map(m=>[m.fromMe,m.text])).toEqual([[false,"hello"],[true,"hi there 👋"]]);
});

test("Direct: a refused click on Send is pressed once more only while our text is still in the box",async()=>{
  const send=async(sentAnyway:boolean,why="Browser refused the input")=>{
    let snap=directFixture(), presses=0;
    const result=await directChat("send","fixture","Room",undefined,10,"hi there 👋",async()=>{},()=>{},()=>{},()=>{},{
      inbox:async()=>snap, directInput:async(_ref,text)=>{
        if(text!==undefined){snap=directFixture(text);return;}
        presses++;
        if(presses>1||sentAnyway)snap=directFixture("",true);
        if(presses===1)throw new Error(why);
      }
    }).catch(e=>e.message);
    return {result,presses};
  };
  expect(await send(false)).toEqual({result:{ok:true,sent:true},presses:2});
  expect(await send(true)).toEqual({result:{ok:true,sent:true},presses:1}); // it had gone out after all: never twice
  expect(await send(false,"Browser input failed")).toEqual({result:"Browser input failed",presses:1}); // no answer: it may still go out
});

function personPage(o:{handle?:string; group?:boolean; draft?:string; sent?:boolean; search?:string; results?:string[][]; path?:string}):Snapshot {
  const handle=o.handle;
  return {page:{url:"https://www.instagram.com/direct/"+(handle?"t/9/":"inbox/")},outline:[
    '- button "fixture Down Chevron Icon"','- button "New message"','- textbox "Search"',
    ...(o.results??[]).flatMap(r=>[`- button "User avatar ${r.join(" ")}"`,...r.map(t=>`- statictext "${t}"`)]),
    ...(handle?[`- link "Open the profile page of ${handle}"`,'- heading "Sam"',
      ...(o.group?['- button "Open the details of the chat"']:o.sent?['- button "Conversation information"']:[]),
      ...(o.sent?['- article "hi"','- image "Reply to message from fixture"']:[]),'- textbox "Message..."']:[]),
  ].join("\n"),refs:[{role:"textbox",name:"Search",value:o.search??"",ref:"search"},
    ...(o.results??[]).map((r,i)=>({role:"button",name:"User avatar "+r.join(" "),ref:"hit"+i})),
    ...(handle?[{role:"textbox",name:"Message...",value:o.draft??"",ref:"box"}]:[]),
    ...(o.draft?[{role:"button",name:"Send",ref:"send"}]:[])]};
}

test("Direct by handle: opens and sends only to exactly that account, one to one",async()=>{
  const send=async(results:string[][], opens:Parameters<typeof personPage>[0], op:"send"|"read"="send", who="@sam.w")=>{
    let snap=personPage({}), refusals=1;
    const typed:string[]=[];
    const result=await directChat(op,"fixture",who,undefined,10,"hi",async()=>{},()=>{},()=>{},()=>{},{
      inbox:async()=>snap, look:async()=>snap, directInput:async(ref,text)=>{
        if(ref==="search"){ if(refusals-->0) throw new Error("Browser refused the input"); snap=personPage({search:text,results}); }
        else if(ref.startsWith("hit")) snap=personPage(opens);
        else if(ref==="box"){ typed.push(text!); snap=personPage({...opens,draft:text}); }
        else snap=personPage({...opens,sent:true});
      }
    },1).catch(e=>e.message);
    return {result,typed};
  };
  const others=[["Sam","sam_w"],["Fan","sam.w.fan","I love sam.w"],["Bio only","other","sam.w"]];
  expect(await send([...others,["Sam","sam.w"]],{handle:"sam.w"})).toEqual({result:{ok:true,sent:true},typed:["hi"]});
  expect((await send([["sam.w"]],{handle:"sam.w"},"read")).result).toMatchObject({ok:true,chat:{name:"@sam.w"},messages:[]});
  expect(await send(others,{handle:"sam_w"})).toEqual({result:"no_chat",typed:[]});
  expect(await send([["Sam","sam.w"]],{handle:"sam_w"})).toEqual({result:"unreadable",typed:[]});      // another account opened
  expect(await send([["Sam","sam.w"]],{handle:"sam.w",group:true})).toEqual({result:"unreadable",typed:[]});
  expect(await send([],{},"send","@fixture")).toEqual({result:"no_chat",typed:[]});                     // itself
},20000);
