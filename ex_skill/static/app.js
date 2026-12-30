"use strict";
// Drafts and model context stay in this tab. Only the local server talks to the OS key store.
const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="ex-token"]').content;
const modes = {full:"完整角色", memory:"仅记忆", persona:"仅性格"};
const services = {
  openai:"OpenAI 官方", deepseek:"DeepSeek", qwen:"通义千问", glm:"智谱 GLM",
  gemini:"Google Gemini", mistral:"Mistral AI", ollama:"Ollama 本机", custom:"自定义 · OpenAI 兼容接口"
};
let presets={}, savedConfig=null;
const sessions = new Map();
let profiles = [], root = "", current = null, config = null, timer, locked = false;
const thumb = matchMedia("(max-width:740px)");
let sidebarCollapsed = false, sidebarWrite = Promise.resolve();

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}
function button(text, fn, cls="plain", id="") {
  const node = el("button", cls, text);
  node.type = "button";
  if (id) node.id = id;
  node.onclick = fn;
  return node;
}
function inform(text) {
  if ($("dialog").open) {
    $("dialog-error").textContent = text;
    $("dialog-error").hidden = false;
    return;
  }
  clearTimeout(timer);
  $("notice").textContent = text;
  $("notice").hidden = false;
  timer = setTimeout(() => $("notice").hidden = true, 4800);
}
async function api(action, payload={}) {
  let response, result;
  try {
    response = await fetch("/api/" + action, {
      method:"POST", headers:{"Content-Type":"application/json", "X-Ex-Skill":token},
      body:JSON.stringify(payload), cache:"no-store", redirect:"error", keepalive:action==="sidebar"
    });
    result = await response.json();
  } catch {
    throw Error("本机服务没有响应，请确认程序仍在运行。");
  }
  if (!response.ok) throw Error(result.error || "本次操作未完成。");
  return result;
}
function setBusy(value) {
  locked = value;
  $("close").disabled = value;
  for (const b of $("dialog").querySelectorAll("#actions button,#body button,#body input,#body textarea,#body select")) {
    b.disabled = value;
  }
}
async function run(work, label="正在处理…", target=null) {
  if (locked) return;
  const primary = target || $("actions").querySelector(".primary");
  const previous = primary?.textContent;
  if (primary) primary.textContent = label;
  $("dialog-error").hidden = true;
  setBusy(true);
  try { await work(); }
  catch (err) { inform(err.message); }
  finally {
    if (primary) primary.textContent = previous;
    setBusy(false);
  }
}
function closeDialog() {
  cancelDialog=closeDialog;
  $("dialog").close(); $("body").replaceChildren(); $("actions").replaceChildren();
}
let cancelDialog = closeDialog;
function modal(title, nodes, actions=[], onCancel=closeDialog) {
  cancelDialog=onCancel;
  $("notice").hidden = $("menu").hidden = $("emojis").hidden = $("dialog-error").hidden = true;
  $("dialog-title").textContent = title;
  $("body").replaceChildren(...nodes);
  $("actions").replaceChildren(...actions);
  $("actions").hidden = !actions.length;
  if (!$("dialog").open) $("dialog").showModal();
  $("body").scrollTop = 0;
}
$("close").onclick = () => cancelDialog();
$("dialog").oncancel = e => {e.preventDefault(); if (!locked) cancelDialog();};
function field(title, id, value="", type="text", hint="") {
  const label = el("label", "", title);
  const input = el(type==="textarea" ? "textarea" : "input");
  input.id = id;
  if (type==="textarea") input.rows=5;
  else input.type=type;
  if (type !== "file") input.value=value;
  input.autocomplete="off"; input.spellcheck=false;
  label.append(input);
  if(hint) label.append(el("small","",hint));
  return label;
}
function select(title,id,options,value) {
  const label = el("label","",title);
  const ctl = el("select");
  ctl.id = id;
  for (const [key,display] of Object.entries(options)) ctl.add(new Option(display,key));
  ctl.value=value;
  label.append(ctl);
  return label;
}
const p = text => el("p","",text);
const primary = (text,fn,id) => button(text,fn,"primary",id);
const dataBlock = (title,text) => [el("h3","",title),el("div","copy",text)];

function avatar(profile) {
  const result = el("div","avatar");
  if (profile.avatar) {
    const img=el("img");
    img.alt="";
    img.src=profile.avatar;
    result.append(img);
  } else {
    // Only this constant illustration is parsed as markup. Account strings use textContent.
    result.innerHTML='<svg viewBox="0 0 64 64" aria-hidden="true"><rect width="64" height="64" fill="#e7ecee"/><g fill="#aebcc2"><circle cx="32" cy="23.5" r="12.5"/><path d="M6 64c0-13 11-23 26-23s26 10 26 23Z"/></g></svg>';
  }
  return result;
}
// A remark is only a local label. Session keys and model payloads use the archive.
const originalName=profile=>profile.name||profile.slug;
const displayName=profile=>profile.remark||originalName(profile);
const remarkHint="仅在本机显示和搜索，不会发给模型。留空保存可恢复原名。";
function editRemark(profile) {
  const contact=session(profile);
  const original=originalName(profile);
  const identity=el("div","remark-contact");
  const names=el("div");
  names.append(el("strong","","原名 · "+original));
  if(profile.handle&&profile.handle!==original) names.append(el("small","","账号 · "+profile.handle));
  if(!profile.handle&&profile.slug!==original) names.append(el("small","","代号 · "+profile.slug));
  identity.append(avatar(profile),names);
  const label=field("备注名","remark",profile.remark||"","text",remarkHint);
  const input=label.querySelector("input");
  input.placeholder=original;
  const resetName=button("恢复原名",()=>{
    input.value="";
    input.focus();
  },"","remark-reset");
  resetName.hidden=!profile.remark;
  const save=()=>run(async()=>{
    const value=input.value.trim();
    if(Array.from(value).length>40||/[\p{Cc}\p{Cs}\p{Zl}\p{Zp}]|(?!\u200d)\p{Cf}/u.test(input.value)){
      throw Error("备注名限一行，最多 40 个字符。");
    }
    if(value===(profile.remark||"")) return closeDialog();
    const result=await api("remark",{slug:profile.slug,remark:value,confirmed:true});
    // Don't redraw the conversation. Scroll position, drafts and pending replies stay intact.
    contact.profile.remark=result.remark;
    if(current===contact) $("name").textContent=displayName(contact.profile);
    closeDialog();
    contacts();
    inform(result.remark?"备注已保存。":"已恢复原名。");
  },"保存中…");
  input.onkeydown=event=>{
    if(event.key==="Enter"&&!event.isComposing&&event.keyCode!==229){
      event.preventDefault();
      save();
    }
  };
  modal("设置备注",[identity,label],[resetName,button("取消",closeDialog),primary("保存",save,"remark-save")]);
  input.focus();
}

// Only the approved square leaves the browser. Original bytes and EXIF stay out of requests.
function editAvatar(profile) {
  const name=displayName(profile);
  const display=el("div","avatar-editor");
  const initial=avatar(profile);
  const crop=el("div","crop"), canvas=el("canvas"), size=256;
  canvas.width=canvas.height=size;
  canvas.tabIndex=0;
  canvas.setAttribute("aria-label","拖动图片或使用方向键调整位置");
  const ctx=canvas.getContext("2d",{alpha:false});
  crop.append(canvas);
  const zoom=field("缩放","zoom","1","range");
  zoom.className="zoom";
  const slider=zoom.querySelector("input");
  slider.min="1"; slider.max="4"; slider.step="0.01";
  const hint=p("拖动图片调整位置，圆圈内是显示区域。");
  crop.hidden=zoom.hidden=hint.hidden=true;
  display.append(initial,crop,zoom,hint);
  const chooser=field("选择图片","avatar-file","","file","支持 JPG、PNG、WebP，最大 8 MiB。");
  const file=chooser.querySelector("input");
  file.accept="image/jpeg,image/png,image/webp";
  const note=p("仅在本机保存裁剪后的头像，不会把图片发送给模型。");
  let image=null, sequence=0, pointer=null, dx=0, dy=0;
  function release() {
    sequence++;
    if(image) image.close();
    image=null;
  }
  function paint(){
    if(!image) return;
    const side=Math.min(image.width,image.height)/Number(slider.value);
    const maxX=(image.width/side-1)*size/2, maxY=(image.height/side-1)*size/2;
    dx=Math.max(-maxX,Math.min(maxX,dx));
    dy=Math.max(-maxY,Math.min(maxY,dy));
    const x=(image.width-side)/2-dx*side/size;
    const y=(image.height-side)/2-dy*side/size;
    ctx.fillStyle="#fff"; ctx.fillRect(0,0,size,size);
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(image,x,y,side,side,0,0,size,size);
  }
  slider.oninput=paint;
  canvas.onpointerdown=e=>{
    if(locked||!image||!e.isPrimary) return;
    canvas.setPointerCapture(e.pointerId);
    pointer={id:e.pointerId,x:e.clientX,y:e.clientY,dx,dy};
  };
  canvas.onpointermove=e=>{
    if(locked||pointer?.id!==e.pointerId) return;
    const scale=size/canvas.getBoundingClientRect().width;
    dx=pointer.dx+(e.clientX-pointer.x)*scale;
    dy=pointer.dy+(e.clientY-pointer.y)*scale;
    paint();
  };
  canvas.onlostpointercapture=()=>{pointer=null;};
  canvas.onkeydown=e=>{
    if(locked||!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown"].includes(e.key))return;
    e.preventDefault();
    if(e.key==="ArrowLeft")dx-=5;
    if(e.key==="ArrowRight")dx+=5;
    if(e.key==="ArrowUp")dy-=5;
    if(e.key==="ArrowDown")dy+=5;
    paint();
  };
  function save(value) {
    return run(async()=>{
      const result=await api("avatar",{slug:profile.slug,confirmed:true,avatar:value});
      const contact=session(profile);
      contact.profile.avatar=result.avatar;
      profile.avatar=result.avatar;
      closeDialog();
      contacts();
      if(current===contact){
        $("portrait").replaceChildren(avatar(contact.profile));
        for(const old of $("messages").querySelectorAll(".avatar")) old.replaceWith(avatar(contact.profile));
      }
      inform(value?"头像已更新。":"已恢复默认头像。");
    },"保存中…");
  }
  const confirm=primary("保存头像",()=>{
    if(image) return save(canvas.toDataURL("image/jpeg",.90));
  },"avatar-save");
  confirm.hidden=true;
  const restore=button("恢复默认",()=>{
    release();
    modal("恢复默认头像？",[p("将移除「"+name+"」的自定义头像，聊天和人物档案不变。")],
      [button("取消",closeDialog),primary("确认恢复",()=>save(""),"avatar-confirm-reset")]);
  },"","avatar-reset");
  restore.hidden=!profile.avatar;
  file.onchange=async()=>{
    const selected=file.files[0];
    if(!selected) return;
    release();
    const seq=sequence;
    crop.hidden=zoom.hidden=hint.hidden=confirm.hidden=true;
    initial.hidden=false;
    $("dialog-error").hidden=true;
    file.value="";
    if(!["image/jpeg","image/png","image/webp"].includes(selected.type)||
       !selected.size||selected.size>8*1024*1024) return inform("请选择 8 MiB 以内的 JPG、PNG 或 WebP 图片。");
    try {
      const decoded=await createImageBitmap(selected);
      if(seq!==sequence||!file.isConnected){decoded.close();return;}
      image=decoded;
      if(!image.width||!image.height||image.width*image.height>50000000){
        release();return inform("图片尺寸异常或超过 5000 万像素，请换一张小图。");
      }
      slider.value="1"; dx=dy=0;
      paint();
      initial.hidden=true;
      crop.hidden=zoom.hidden=hint.hidden=confirm.hidden=false;
      $("body").scrollTop=0;
    }catch{
      if(seq===sequence){release();inform("图片无法读取，请换一张有效图片或更新浏览器。");}
    }
  };
  modal("更换头像 · "+name,[display,chooser,note],[restore,button("取消",closeDialog),confirm]);
  $("dialog").addEventListener("close",release,{once:true});
}

// Load only the open contact's image. A delayed read must never paint a different room.
let roomPaper=null;
function showPaper(container,url) {
  container.replaceChildren();
  container.hidden=!url;
  if (!url) return;
  const picture=el("img");
  picture.alt="";
  picture.src=url;
  container.append(picture);
}
function loadPaper(profile) {
  if(roomPaper?.profile===profile) return;
  const state={profile,url:"",failed:false};
  roomPaper=state;
  showPaper($("wallpaper"),"");
  state.ready=api("get-background",{slug:profile.slug}).then(({background})=>{
    if(roomPaper!==state) return;
    state.url=background;
    showPaper($("wallpaper"),background);
  }).catch(()=>{
    state.failed=true;
    if(roomPaper===state&&!$("dialog").open) inform("聊天背景无法读取，已暂用白底。");
  });
}
async function pictureData(file){
  if(!["image/jpeg","image/png","image/webp"].includes(file.type)||!file.size||file.size>12*1024*1024)
    throw Error("请选择 12 MiB 以内的 JPG、PNG 或 WebP 图片。");
  const image=await createImageBitmap(file).catch(()=>null);
  if(!image) throw Error("图片无法读取，请换一张有效图片。");
  try{
    if(!image.width||!image.height||image.width*image.height>50000000)
      throw Error("图片尺寸异常或超过 5000 万像素，请换一张小图。");
    const scale=Math.min(1,1920/Math.max(image.width,image.height));
    const canvas=el("canvas");
    canvas.width=Math.max(1,Math.round(image.width*scale));
    canvas.height=Math.max(1,Math.round(image.height*scale));
    const ctx=canvas.getContext("2d",{alpha:false});
    ctx.fillStyle="#fff";ctx.fillRect(0,0,canvas.width,canvas.height);
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(image,0,0,canvas.width,canvas.height);
    let data=canvas.toDataURL("image/jpeg",.87);
    if(data.length>4*1024*1024) data=canvas.toDataURL("image/jpeg",.72);
    if(!data.startsWith("data:image/jpeg;base64,")||data.length>4*1024*1024)
      throw Error("图片处理失败，请选一张较小的图片。");
    return data;
  }finally{image.close();}
}
const paperHint="仅用于当前联系人。图片居中铺满，仅在本机保存，不发给模型。";
async function editPaper(){
  const state=roomPaper;
  if(!state) return;
  await state.ready;
  if(roomPaper!==state||$("dialog").open||current?.profile!==state.profile) return;
  let staged=state.url, selection=0;
  const preview=el("div","paper-preview");
  const layer=el("div","wallpaper"),mine=el("div","mine");
  mine.append(el("div","bubble","好呀，明天见。"));
  preview.append(layer,el("div","bubble","明天见？"),mine);
  const status=el("p","",state.failed?"原背景无法读取":staged?"当前背景":"当前背景 · 纯白");
  status.id="background-state";
  const chooser=field("选择图片","background-file","","file","支持 JPG、PNG、WebP，最大 12 MiB。");
  const input=chooser.querySelector("input");
  input.accept="image/jpeg,image/png,image/webp";
  const save=primary("保存",()=>run(async()=>{
    const result=await api("background",{slug:state.profile.slug,background:staged,confirmed:true});
    state.url=result.background;
    state.failed=false;
    if(roomPaper===state) showPaper($("wallpaper"),state.url);
    closeDialog();
    inform(state.url?"聊天背景已更新。":"已恢复白色背景。");
  },"保存中…"),"background-save");
  const reset=button("恢复白底",()=>{
    selection++;
    stage("","白底预览 · 保存后生效");
  },"","background-reset");
  function stage(url,description){
    staged=url;
    status.textContent=description;
    $("dialog-error").hidden=true;
    showPaper(layer,url);
    save.disabled=!state.failed&&url===state.url;
    reset.hidden=!url&&!state.failed;
  }
  input.onchange=async()=>{
    const file=input.files[0];
    if(!file)return;
    const version=++selection;
    input.value="";
    save.disabled=true;
    status.textContent="正在生成预览…";
    try{
      const value=await pictureData(file);
      if(input.isConnected&&version===selection){
        stage(value,"图片预览 · 保存后生效");
        $("body").scrollTop=0;
      }
    }catch(error){
      if(input.isConnected&&version===selection){
        stage(staged,"选择图片后可预览");
        inform(error.message);
      }
    }
  };
  stage(staged,status.textContent);
  modal("聊天背景 · "+displayName(state.profile),[status,preview,chooser,p(paperHint)],
    [reset,button("取消",closeDialog),save]);
}

function session(profile) {
  if (!sessions.has(profile.slug)) sessions.set(profile.slug,{profile,mode:profile.recent?.mode||"full",byMode:new Map()});
  return sessions.get(profile.slug);
}
function thread(chat=current) {
  if (!chat.byMode.has(chat.mode)) chat.byMode.set(chat.mode,{
    lines:[],context:[],draft:"",revision:"",pending:"",ready:false,loading:false,
    epoch:"",before:null,readError:""
  });
  return chat.byMode.get(chat.mode);
}
// The display transcript and the explicitly authorised model context are separate arrays.
async function loadTranscript(chat,older=false){
  const mode=chat.mode, t=thread(chat);
  if(t.loading || (older?!t.before:t.ready))return;
  t.loading=true;
  t.readError="";
  if(!older&&current===chat)draw();
  const query={slug:chat.profile.slug,mode};
  if(older)query.before=t.before;
  let preserve=older;
  try{
    const page=await api("history",query);
    if(chat.byMode.get(mode)!==t)return;
    if(older&&page.epoch!==t.epoch){
      // A different page cleared the conversation while the reader was looking back.
      t.lines=[]; t.context=[]; t.revision=""; t.ready=false; t.before=null;
      preserve=false;
      throw Error("本地记录已更改，请重新加载。");
    }
    if(older)t.lines.unshift(...page.lines);
    else t.lines=page.lines;
    t.epoch=page.epoch;
    t.before=page.before;
    t.ready=true;
  }catch(err){
    t.readError=err.message;
  }finally{
    t.loading=false;
    if(chat.byMode.get(mode)===t&&current===chat&&chat.mode===mode){
      draw(preserve);contacts();
    }
  }
}
// Hiding changes only visibility. Delete must complete on disk before clearing the UI.
function leaveRoom(){
  current=null;
  roomPaper=null;
  showPaper($("wallpaper"),"");
  $("head").hidden=$("messages").hidden=$("composer").hidden=true;
  $("menu").hidden=$("emojis").hidden=$("welcome").hidden=true;
  $("portrait").replaceChildren();
  $("name").textContent=$("message").value="";
  $("messages").replaceChildren();
  $("app").classList.remove("chatting");
  $("idle").hidden=false;
}
async function changeVisibility(chat,hidden,remove=false){
  if(locked||chat.savingVisibility) return;
  const profile=chat.profile, fromDialog=$("dialog").open;
  $("menu").hidden=true;
  chat.savingVisibility=true;
  if(fromDialog)setBusy(true);
  try{
    const update={slug:profile.slug,hidden,confirmed:true};
    await persistVisibility(update,remove);
    chat.profile.hidden=hidden;
    if(remove){
      // Drop references so even a late reply can't resurrect a removed conversation.
      delete chat.profile.recent;
      chat.byMode.clear();
      sessions.delete(profile.slug);
    }
    if(fromDialog) closeDialog();
    $("search").value="";
    if(!hidden){
      choose(chat.profile);
    }else{
      if(current===chat)leaveRoom();
      contacts();
      inform(remove?"已删除对话。搜索联系人可重新开始。":"已隐藏。搜索原名或备注可恢复。");
    }
  }catch(err){inform(err.message);}
  finally{
    chat.savingVisibility=false;
    if(fromDialog) setBusy(false);
  }
}
function persistVisibility(update,remove){
  if(remove)return api("delete-history",{slug:update.slug,confirmed:true});
  return api("visibility",update);
}
function confirmDelete(chat){
  const name=displayName(chat.profile);
  modal("删除与「"+name+"」的对话？",[
    p("将删除这台设备上该联系人所有模式的聊天记录，清除本页草稿，并移出会话列表。此操作无法撤销。"),
    p("保留角色档案、记忆、性格、头像、备注和聊天背景。搜索联系人可以重新开始。")
  ],[button("取消",closeDialog,"plain","cancel-delete"),
    primary("确认删除",()=>changeVisibility(chat,true,true),"confirm-delete")]);
}
function chatOptions(chat){
  if($("dialog").open||chat.savingVisibility) return;
  const hidden=!!chat.profile.hidden;
  const toggle=button(hidden?"恢复到会话列表":"不显示该聊天",
    ()=>changeVisibility(chat,!hidden),"choice","toggle-chat");
  toggle.append(el("small","",hidden?"恢复显示并打开对话。":"保留消息和草稿，可以通过搜索恢复。"));
  const remove=button("删除对话",()=>confirmDelete(chat),"choice danger","remove-chat");
  remove.append(el("small","","删除所有模式的本地聊天记录，保留联系人档案。"));
  modal(displayName(chat.profile),[toggle,remove],[button("取消",closeDialog)]);
}
function bindChatOptions(wrap,chat){
  let hold,origin;
  const cancel=()=>{clearTimeout(hold);origin=null;};
  wrap.oncontextmenu=event=>{
    event.preventDefault();cancel();chatOptions(chat);
  };
  wrap.onkeydown=event=>{
    if(event.key==="ContextMenu"||(event.key==="F10"&&event.shiftKey)){
      event.preventDefault();chatOptions(chat);
    }
  };
  wrap.onpointerdown=event=>{
    cancel();
    if(event.pointerType==="mouse"||!event.isPrimary||event.button!==0) return;
    origin={x:event.clientX,y:event.clientY};
    hold=setTimeout(()=>{
      if(origin&&wrap.isConnected)chatOptions(chat);
      cancel();
    },520);
  };
  wrap.onpointermove=event=>{
    if(origin&&Math.hypot(origin.x-event.clientX,origin.y-event.clientY)>10)cancel();
  };
  wrap.onpointerup=wrap.onpointercancel=wrap.onpointerleave=cancel;
}

// A narrow window uses the existing list/back navigation without changing the desktop preference.
function compactSidebar() {
  return sidebarCollapsed && !thumb.matches;
}
function layoutSidebar() {
  const compact=compactSidebar(), toggle=$("sidebar-toggle");
  document.documentElement.classList.toggle("sidebar-compact",compact);
  toggle.hidden=false;
  toggle.title=compact?"展开会话列表":"收起会话列表";
  toggle.setAttribute("aria-label",toggle.title);
  toggle.setAttribute("aria-expanded",String(!compact));
  if(compact){
    $("search").value="";
    $("settings").setAttribute("aria-label","模型设置");
  }else $("settings").removeAttribute("aria-label");
}
function resizeSidebar() {
  // Preserve the visible message across line wraps, or stay pinned to the latest reply.
  const area=$("messages"), top=area.getBoundingClientRect().top;
  const bottom=area.scrollHeight-area.scrollTop-area.clientHeight<3;
  const anchor=!bottom && Array.from(area.children).find(node=>node.getBoundingClientRect().bottom>top);
  const offset=anchor && anchor.getBoundingClientRect().top-top;
  layoutSidebar();
  contacts();
  $("contacts").querySelector(".selected")?.scrollIntoView({block:"nearest"});
  if(bottom) area.scrollTop=area.scrollHeight;
  else if(anchor) area.scrollTop+=anchor.getBoundingClientRect().top-area.getBoundingClientRect().top-offset;
}
function setSidebar(collapsed) {
  if(thumb.matches) return;
  sidebarCollapsed=collapsed;
  resizeSidebar();
  // Serialize rapid toggles. The app may reopen on a different local port.
  sidebarWrite=sidebarWrite.then(()=>api("sidebar",{collapsed,confirmed:true})).catch(()=>{
    if(sidebarCollapsed===collapsed) inform("本次已切换，未能保存侧栏偏好。");
  });
}

function contacts() {
  const term = $("search").value.trim().toLowerCase();
  $("contacts").replaceChildren();
  const shown=profiles.filter(o=>term?[o.remark,o.name,o.handle,o.slug].some(v=>v?.toLowerCase().includes(term)):!o.hidden);
  $("count").textContent = shown.length || "";
  for (const profile of shown) {
    const chat = session(profile);
    const wrap=el("div","contact-row");
    const row = button("", () => {
      if($("dialog").open||chat.savingVisibility)return;
      if(profile.hidden)return changeVisibility(chat,false);
      if(compactSidebar() && current===chat) return $("message").focus({preventScroll:true});
      choose(profile);
    }, "select-contact");
    row.dataset.slug=profile.slug;
    row.setAttribute("aria-current", String(current === chat));
    if(current===chat) wrap.classList.add("selected");
    bindChatOptions(wrap,chat);
    $("contacts").append(wrap);
    if(compactSidebar()){
      row.title=displayName(profile);
      row.setAttribute("aria-label",row.title);
      row.append(avatar(profile));
      wrap.append(row);
      continue;
    }
    const photo=button("",()=>{if(!$("dialog").open)editAvatar(profile);},"edit-avatar");
    photo.title="更换头像";
    photo.setAttribute("aria-label","更换"+displayName(profile)+"的头像");
    photo.append(avatar(profile));
    const box=el("div","address"), title=el("span");
    title.append(el("b","",displayName(profile)));
    const t=thread(chat);
    const last=profile.hidden?null:(t.lines.at(-1)||(!t.ready&&profile.recent?.mode===chat.mode?profile.recent:null));
    if (last) title.append(el("time","",dayLabel(last.at)==="今天"?clock(last.at):dayLabel(last.at)));
    box.append(title,el("small","",profile.hidden?"已隐藏 · 点击恢复":last?.content || (profile.issues.length?"档案待检查":"开始对话")));
    row.append(box);
    const more=button("",()=>chatOptions(chat),"row-actions");
    more.setAttribute("aria-label",displayName(profile)+"的会话选项");
    more.innerHTML='<svg aria-hidden="true"><use href="#i-more"/></svg>';
    wrap.append(photo,row,more);
  }
  if (!shown.length) {
    const empty=p(term?"没有找到联系人。":profiles.length?"暂无会话。搜索原名或备注可恢复。":"点右上角的「＋」添加联系人，再填写资料。手动创建无需密钥，聊天前可在下方配置模型。");
    if(!term&&!profiles.length)empty.className="first-contact";
    $("contacts").append(empty);
  }
}
async function load(preferred) {
  const response = await api("list");
  if(!preferred){
    sidebarCollapsed=response.sidebar_collapsed===true;
    layoutSidebar();
  }
  profiles=response.profiles.sort((a,b)=>(b.recent?.at||0)-(a.recent?.at||0)||
    (b.added||"").localeCompare(a.added||""));
  for (const profile of profiles) session(profile).profile=profile;
  root=response.base_dir;
  $("welcome").hidden=profiles.length>0;
  const first=profiles.find(item=>item.slug===preferred&&!item.hidden)||profiles.find(item=>!item.hidden);
  if (first) choose(first, !!preferred);
  else {if(profiles.length)leaveRoom();contacts();}
  if(response.warning)inform(response.warning);
}
function choose(profile, enter=true) {
  current=session(profile);
  loadPaper(profile);
  if (enter) $("app").classList.add("chatting");
  $("welcome").hidden=$("idle").hidden=true;
  $("head").hidden=$("messages").hidden=$("composer").hidden=false;
  $("portrait").replaceChildren(avatar(profile));
  $("name").textContent=displayName(profile);
  $("details").title=profile.pending?"填写资料":"查看人物档案";
  $("details").setAttribute("aria-label",$("details").title);
  $("setup-role").hidden=!profile.pending;
  $("mode").querySelector("span").textContent=modes[current.mode];
  $("menu").hidden=$("emojis").hidden=true;
  $("message").value=thread().draft;
  if(thread().ready||thread().loading)draw();
  else loadTranscript(current);
  contacts();
}
function dayLabel(at) {
  const day=new Date(at), now=new Date();
  if(day.toDateString()===now.toDateString())return "今天";
  now.setDate(now.getDate()-1);
  return day.toDateString()===now.toDateString()?"昨天":day.toLocaleDateString("zh-CN");
}
function draw(preserve=false) {
  const area=$("messages"), t=thread();
  const previous=area.scrollHeight-area.scrollTop;
  area.replaceChildren();
  if(t.readError)area.append(el("p","empty",t.readError));
  if(t.before||t.readError){
    const older=button(t.readError?"重新加载":"加载更早的消息",()=>{
      older.disabled=true;
      older.textContent="正在加载…";
      loadTranscript(current,t.ready);
    },"history-link","load-older");
    older.disabled=t.loading;
    area.append(older);
  }
  if(!t.ready&&t.loading)area.append(el("p","empty","正在读取本地记录…"));
  else if(t.ready&&!t.lines.length&&!t.pending&&current.profile.pending){
    const intro=el("div","empty-person");
    intro.append(avatar(current.profile),el("strong","",displayName(current.profile)),
      button("填写资料",startIntake,"secondary","fill-profile"),
      el("small","","资料可以稍后补充。填写前，模型不具备这个角色的记忆和性格。"));
    area.append(intro);
  }else if(t.ready&&!t.lines.length&&!t.pending){
    area.append(el("p","empty","这里是 AI 模拟对话。收到回复后，消息会保存在本机。"));
  }
  if(t.ready&&!t.lines.length&&!t.pending&&!config){
    const link=button(savedConfig?"补填 API Key 后开始聊天":"配置聊天模型",()=>settings(),"open-settings","chat-settings");
    (area.querySelector(".empty-person")||area).append(link);
  }
  let lastDay="";
  function dateMarker(at){
    const day=dayLabel(at);
    if(day!==lastDay)area.append(el("div","day",day));
    lastDay=day;
  }
  function line(text, mine, time, busy=false) {
    const row=el("div","line"+(mine?" mine":"")+(busy?" busy":""));
    if (!mine) row.append(avatar(current.profile));
    const block=el("div");
    block.append(el("div","bubble",text));
    if (time) block.append(el("time","",time));
    row.append(block); area.append(row);
  }
  for(const entry of t.lines){
    dateMarker(entry.at);
    line(entry.content,entry.role==="user",clock(entry.at));
    if(entry.warning)area.append(el("p","history-warning",entry.warning));
  }
  if(t.pending) { dateMarker(t.sentAt);line(t.pending,true); line("•••",false,"",true); }
  area.scrollTop=preserve?area.scrollHeight-previous:area.scrollHeight;
  updateInput();
}
function updateInput(){
  $("message").disabled=!!thread().pending;
  $("send").disabled=!thread().ready||!!thread().pending||!$("message").value.trim();
  $("smile").disabled=!!thread().pending;
}

function localAddress(address){
  try{return ["localhost","[::1]","127.0.0.1"].includes(new URL(address).hostname);}
  catch{return false;}
}
function useSettings(result, temporaryKey=""){
  presets=result.presets;
  savedConfig=result.config;
  config=null;
  if(savedConfig&&(savedConfig.remembered||temporaryKey||localAddress(savedConfig.base_url))){
    config={...savedConfig};
    if(!savedConfig.remembered&&temporaryKey)config.api_key=temporaryKey;
  }
  $("status").textContent=config?services[config.provider]:savedConfig?"待填密钥":"未配置";
  $("welcome-settings").textContent=config?"查看模型设置":savedConfig?"补填 API Key":"先配置聊天模型";
  $("welcome-note").textContent=config?services[config.provider]+" · "+config.model:"手动创建角色无需 API Key";
  // Re-approve even if the endpoint stayed the same. Recovered transcripts are display only.
  for(const chat of sessions.values()) for(const t of chat.byMode.values()){
    t.revision=""; t.context=[];
  }
  if(current&&thread().ready&&!thread().lines.length)draw();
}
// Reveal only the editable DOM input. Never refill it from session or keychain credentials.
function keyField(){
  const field=el("div","key-field"),label=el("label","","API Key");
  label.htmlFor="key";
  const row=el("div","key-entry"),input=el("input");
  input.id="key";
  input.autocomplete="new-password";
  input.spellcheck=false;
  input.setAttribute("autocapitalize","none");
  input.setAttribute("autocorrect","off");
  const eye=button("",()=>show(input.type==="password"),"icon","toggle-key");
  eye.setAttribute("aria-controls","key");
  eye.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/><path class="eye-slash" d="m3 3 18 18"/></svg>';
  function show(visible){
    input.type=visible?"text":"password";
    eye.title=visible?"隐藏 API Key":"显示 API Key";
    eye.setAttribute("aria-label",eye.title);
    eye.setAttribute("aria-pressed",String(visible));
  }
  show(false);
  row.append(input,eye);
  field.append(label,row);
  return {field,input,mask:()=>show(false)};
}
function maskVisibleKey(){
  if($("key")?.type==="text")$("toggle-key")?.click();
}
window.addEventListener("blur",maskVisibleKey);
document.addEventListener("visibilitychange",()=>{if(document.hidden)maskVisibleKey();});
function settings(next=null, cancel=closeDialog) {
  const active=savedConfig?.provider||"openai";
  if(!presets[active])return inform("未能读取模型设置，请检查本机服务并刷新页面。");
  const choice=select("模型服务","provider",services,active);
  const key=keyField();
  const url=field("服务地址","url",savedConfig?.base_url||presets[active].base_url,"url");
  const urlHint=el("small");
  url.append(urlHint);
  const model=field("模型名称","model",savedConfig?.model||presets[active].model);
  const modelHint=el("small");
  model.append(modelHint);
  const remember=el("label","remember");
  const toggle=el("input");
  toggle.type="checkbox";toggle.id="remember-key";toggle.checked=!!savedConfig?.remembered;
  remember.append(toggle,el("span","","用系统凭据库记住 API Key"));
  const hint=p("模型和地址保存在本机。默认只在本页使用密钥。");
  const caption=p("");
  const status=el("small","connection-status");
  status.setAttribute("role","status");
  const timing=el("small","connection-time");
  const reset=button("清除设置",()=>{
    modal("清除模型设置？",[p("删除本机保存的模型配置及对应密钥。已有联系人、档案和聊天记录会保留。")],
      [button("取消",()=>settings(next,cancel)),primary("确认清除",()=>run(async()=>{
        useSettings(await api("forget-settings",{confirmed:true}));
        cancel();
      }),"forget-settings")],()=>settings(next,cancel));
  },"text-button danger","clear-settings");
  reset.hidden=!savedConfig;
  const check=button("测试连接",()=>run(async()=>{
    status.textContent=timing.textContent="";
    const started=Date.now();
    await api("test-connection",{config:read(),confirmed:true});
    status.textContent="连接成功";
    timing.textContent=Math.max(0,Date.now()-started)+" ms";
  },"测试中…",check),"secondary","test-connection");
  const testRow=el("div","test-row");
  testRow.append(check,status,timing);
  function read(){
    key.mask();
    const provider=$("provider").value;
    const base_url=($("url").value.trim()||presets[provider].base_url).replace(/\/+$/,"");
    const model=$("model").value.trim()||presets[provider].model;
    if(!model||!base_url)throw Error("请补全模型名和服务地址。");
    if(/^https?:\/\/platform\.openai\.com(?:[/:?#]|$)/i.test(base_url))
      throw Error("这是 OpenAI 管理网页。请选择「OpenAI 官方」，让程序填写服务地址。");
    if((provider==="openai"||/^https:\/\/api\.openai\.com(?:[/:]|$)/i.test(base_url))&&/^openai$/i.test(model))
      throw Error("OpenAI 是服务商名称。请填写模型 ID，例如 "+presets.openai.model+"。");
    if(/\/chat\/completions$/i.test(base_url))throw Error("请填写基础地址，去掉末尾的 /chat/completions。");
    const same=savedConfig&&provider===savedConfig.provider&&
      base_url===savedConfig.base_url&&model===savedConfig.model;
    const api_key=provider==="ollama"?"":$("key").value.trim()||(same&&config?.api_key)||"";
    if(/^https?:\/\//i.test(api_key))throw Error("API Key 栏里是网址，请粘贴服务商生成的密钥。");
    const remembered=!!(same&&savedConfig.remembered&&!api_key);
    if(!api_key&&!remembered&&!localAddress(base_url))throw Error("请为此模型和地址填写 API Key。");
    return {provider,model,base_url,api_key,remembered};
  }
  function refresh(reset){
    const provider=$("provider").value;
    const local=provider==="ollama";
    key.field.hidden=remember.hidden=hint.hidden=local;
    const custom=provider==="custom";
    $("url").readOnly=!custom&&!local&&provider!=="qwen";
    modelHint.textContent=custom?"填写服务商提供的模型 ID。":local?"请填写本机已安装的模型名称。":
      "已填入默认模型，可换成此密钥有权使用的模型 ID。";
    $("model").placeholder=presets[provider].model||"例如 "+presets.openai.model;
    urlHint.textContent=custom?"请填可信的 API 基础地址，密钥会发送到这里。无需添加 /chat/completions。":
      local?"仅支持本机地址。":provider==="qwen"?"地址需与密钥的地域和业务空间匹配。":"";
    urlHint.hidden=!urlHint.textContent;
    $("url").placeholder=presets[provider].base_url||"https://…/v1";
    if(reset){
      $("model").value=presets[provider].model; $("url").value=presets[provider].base_url;
      key.mask();
      $("key").value="";
      toggle.checked=!!savedConfig?.remembered&&savedConfig.provider===provider&&
        $("url").value===savedConfig.base_url&&$("model").value===savedConfig.model;
    }
    const same=config&&provider===config.provider&&$("url").value===config.base_url&&$("model").value===config.model;
    hint.textContent=savedConfig?.remembered&&!toggle.checked?
      "保存后会删除原来记住的密钥。想在本页继续使用，请重新输入。":"模型和地址保存在本机。默认只在本页使用密钥。";
    $("key").placeholder=same&&config.remembered?"已由系统保管，留空沿用":same&&config.api_key?"本页已填写，留空沿用":
      custom?"请输入该接口的密钥":"粘贴 "+services[provider]+" 的 API Key";
    status.textContent=timing.textContent="";
    $("dialog-error").hidden=true;
    caption.textContent=local?"请先在本机启动 Ollama 并准备好模型。测试仅发送一句固定短句。":
      "测试连接会发送一句固定短句来验证模型和密钥，可能计费。不会发送联系人或聊天记录。";
  }
  modal("模型设置",[choice,model,url,key.field,remember,hint,caption,testRow],[
    reset,button("取消",cancel),
    primary("保存",()=>run(async()=>{
      const selected=read();
      const rememberKey=selected.provider!=="ollama"&&toggle.checked;
      const dropKey=selected.remembered&&!rememberKey&&!localAddress(selected.base_url);
      const result=await api("save-settings",{config:selected,remember:rememberKey,confirmed:true});
      useSettings(result,selected.api_key);
      closeDialog();
      if(dropKey){
        if(next)cancel();
        return inform("已从系统凭据库删除密钥。下次调用前请重新填写。");
      }
      if(next)await next();
      else inform(status.textContent?"模型设置已保存。":"模型设置已保存，尚未测试连接。");
    },"保存中…"),"save-settings")
  ],cancel);
  $("provider").onchange=()=>refresh(true);
  toggle.onchange=()=>refresh(false);
  for(const id of ["model","url","key"])$(id).oninput=()=>refresh(false);
  // A key typed for one service must not follow an edited URL to another.
  $("url").oninput=()=>{key.mask();$("key").value="";toggle.checked=false;refresh(false);};
  refresh(false);
}
function serviceNotice(){
  return p(services[config.provider]+" · "+config.model+" · "+config.base_url);
}
function profileView(info) {
  const data=JSON.parse(info.preview);
  const fields=[];
  if (data.memory) fields.push(...dataBlock("关系记忆",data.memory));
  if (data.persona) fields.push(...dataBlock("人物性格",data.persona));
  return fields;
}
function preview(chat) {
  return api("preview",{slug:chat.profile.slug,mode:chat.mode});
}
async function reviewSend(){
  if (!current || !thread().ready || !thread().draft.trim() || thread().pending) return;
  if (!config) return settings(()=>reviewSend());
  const chat=current,t=thread(), mode=chat.mode, selected=config;
  const message=t.draft.trim();
  if (t.revision) return transmit(chat,t,mode,selected,message);
  try {
    const info=await preview(chat);
    if($("dialog").open||current!==chat||chat.mode!==mode||t!==thread()||
       t.draft.trim()!==message||config!==selected||t.pending) return;
    modal("确认本次对话",[serviceNotice(),p("下列档案与新消息将发送给所选模型，附带本次授权后最近 6 轮对话。重新打开后读取的旧消息仅供翻看。"),
      p("收到回复后，本轮消息会保存在本机。请只分享有权使用的内容。"),
      p("档案原名 · "+JSON.parse(info.preview).name),...profileView(info),...dataBlock("这条消息",message)],[
      button("取消",closeDialog),primary("确认并发送",()=>{
        t.revision=info.revision;
        closeDialog();
        transmit(chat,t,mode,selected,message);
      },"approve-send")
    ]);
  }catch(err){inform(err.message);}
}
function clock(at){return new Date(at).toLocaleTimeString("zh-CN",{hour:"2-digit",minute:"2-digit",hour12:false});}
async function transmit(chat,t,mode,selected,message) {
  if(!t.ready||t.pending)return;
  const history=t.context;
  t.sentAt=Date.now();
  t.pending=message; t.draft="";
  $("message").value=""; draw();
  try {
    const response=await api("chat",{slug:chat.profile.slug,mode,message,config:selected,
      confirmed:true,revision:t.revision,history,epoch:t.epoch});
    if(chat.byMode.get(mode)!==t) return;
    const user={role:"user",content:message},assistant={role:"assistant",content:response.reply};
    const at=Date.now();
    t.lines.push({...user,at:t.sentAt},{...assistant,at,warning:response.warning});
    if(selected===config)t.context=[...history,user,assistant].slice(-12);
    if(!response.warning)chat.profile.recent={mode,content:response.reply.slice(0,100),at};
    else { t.context=[]; t.revision=""; }
    profiles=[chat.profile,...profiles.filter(item=>item.slug!==chat.profile.slug)];
  } catch(err) {
    if(chat.byMode.get(mode)!==t) return;
    t.revision=""; t.draft=message;
    t.context=[];
    inform(err.message);
  } finally {
    t.pending="";
    contacts();
    if(current===chat&&t===thread()) {
      $("message").value=t.draft;
      draw(); if(!thumb.matches) $("message").focus();
    }
  }
}
function pickMode() {
  const descriptions={full:"按人物性格对话，结合你们共同的回忆。",memory:"只用关系记忆，帮你回想发生过的事。",persona:"只模拟说话风格，不带入关系记忆。"};
  const options=Object.entries(modes).map(([key,title])=>{
    const option=button(title,()=>{
      current.mode=key; closeDialog(); choose(current.profile);
    },"choice"+(current.mode===key?" active":""));
    option.append(el("small","",descriptions[key]));
    return option;
  });
  modal("对话模式",[...options,p("每种模式的聊天记录在本机分开保存。")]);
}
async function inspect(){
  const chat=current, mode=chat.mode;
  if(chat.profile.pending)return startIntake();
  try{
    const info=await preview(chat);
    if ($("dialog").open||current!==chat||chat.mode!==mode) return;
    modal("人物档案",[p(displayName(chat.profile)+" · "+modes[chat.mode]),
      ...(chat.profile.handle?[p("本机账号 · "+chat.profile.handle)]:[]),
      ...(chat.profile.remark?[p("原名 · "+originalName(chat.profile))]:[]),
      ...chat.profile.issues.map(p),...profileView(info),p("本地目录："+root+" / "+chat.profile.slug)],
      [button("切换模式",pickMode),primary("完成",closeDialog)]);
  }catch(err){inform(err.message);}
}
function reset() {
  $("menu").hidden=true;
  const chat=current,mode=chat.mode,t=thread();
  if(t.pending)return inform("请等本条回复结束后再清空。");
  modal("清空当前模式的记录？",[p("将删除「"+displayName(chat.profile)+"」在「"+modes[mode]+"」模式下的所有本地聊天记录和本页草稿。其他模式及档案不受影响。此操作无法撤销。")],[
    button("取消",closeDialog),
    primary("确认清空",()=>run(async()=>{
      await api("clear-history",{slug:chat.profile.slug,mode,confirmed:true});
      if(chat.profile.recent?.mode===mode)delete chat.profile.recent;
      chat.byMode.delete(mode); closeDialog(); choose(chat.profile);
    },"正在清空…"),"approve-reset")]);
}
$("message").oninput=()=>{thread().draft=$("message").value;updateInput();};
$("compose").onsubmit=event=>{event.preventDefault();reviewSend();};
$("message").onkeydown=event=>{
  if(event.key==="Enter"&&!event.isComposing&&event.keyCode!==229&&!event.shiftKey&&!thumb.matches){
    event.preventDefault(); reviewSend();
  }
};
$("settings").onclick=$("room-settings").onclick=$("welcome-settings").onclick=()=>settings();
$("search").oninput=contacts;
$("more").onclick=()=>$("menu").hidden=!$("menu").hidden;
$("details").onclick=inspect;
$("setup-role").onclick=startIntake;
$("change-remark").onclick=()=>editRemark(current.profile);
$("change-background").onclick=editPaper;
$("hide-chat").onclick=()=>changeVisibility(current,true);
$("delete-chat").onclick=()=>confirmDelete(current);
$("portrait").onclick=$("change-avatar").onclick=()=>editAvatar(current.profile);
$("reset").onclick=reset;
$("back").onclick=()=>$("app").classList.remove("chatting");
$("sidebar-toggle").onclick=()=>setSidebar(!sidebarCollapsed);
$("rail-search").onclick=()=>{
  setSidebar(false);
  $("search").focus();
};
thumb.addEventListener("change",resizeSidebar);
$("mode").onclick=pickMode;
$("smile").onclick=()=>$("emojis").hidden=!$("emojis").hidden;
for(const emoji of ["🙂","🥹","😅","😂","🥰","🙃","😶","😴","😳","🥲","😌","🤔","🙌","👋","👍","🫶","🤍","🌿","🌙","✨","☕","🍉","🐈","🐾"]){
  $("emojis").append(button(emoji,()=>{
    const editor=$("message");
    if(editor.value.length+emoji.length<=editor.maxLength) editor.setRangeText(emoji,editor.selectionStart,editor.selectionEnd,"end");
    editor.oninput(); editor.focus(); $("emojis").hidden=true;
  },""));
}
document.addEventListener("click",e=>{
  if(!e.target.closest("#menu,#more")) $("menu").hidden=true;
  if(!e.target.closest("#smile,#emojis")) $("emojis").hidden=true;
});
document.addEventListener("keydown",e=>{if(e.key==="Escape") $("menu").hidden=$("emojis").hidden=true;});

async function fileData(file) {
  if (!file || !file.size || file.size>8*1024*1024) throw Error("请选择 8 MiB 以内的非空文件。");
  const bytes = new Uint8Array(await file.arrayBuffer());
  let text="";
  for(let i=0;i<bytes.length;i+=16384) text+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(text);
}
function addPerson(){
  const handle=field("账号","handle","","text","只在本机添加 AI 联系人，不会查询账号或发送好友申请。");
  const submit=()=>run(async()=>{
    const handle=$("handle").value.trim();
    if(!handle)throw Error("请输入一个账号。");
    const result=await api("add-contact",{handle,confirmed:true});
    closeDialog(); $("search").value=""; await load(result.slug);
  },"添加中…");
  modal("添加联系人",[handle],[button("取消",closeDialog),primary("添加",submit,"add-contact")]);
  const input=$("handle");
  input.placeholder="微信号、Telegram 用户名或任意代号";
  input.maxLength=128;
  input.onkeydown=e=>{
    if(e.key==="Enter"&&!e.isComposing&&e.keyCode!==229){e.preventDefault();submit();}
  };
  input.focus();
}
function startIntake(){
  $("menu").hidden=true;
  if(!current?.profile.pending)return;
  if([...current.byMode.values()].some(t=>t.pending))return inform("请等本条回复结束后再填写资料。");
  basics({slug:current.profile.slug,sources:[]});
}
function steps(index){
  const node=el("div","steps");
  ["基本信息","添加资料","确认档案"].forEach((label,i)=>{
    node.append(el("span",i<=index?"reached":"",label));
  });
  return node;
}
// These controls and the form they share live only for this contact's open wizard.
function intakeDialog(title, nodes, actions){
  const resume=()=>modal(title,nodes,actions,quit);
  function quit(){
    modal("放弃这次填写的资料？",[p("未保存的修改会丢失。联系人和聊天记录会保留。")],[
      button("继续填写",resume,"plain","resume-intake"),
      button("放弃填写",closeDialog,"plain danger","discard-intake")
    ],resume);
  }
  resume();
}
function basics(form){
  const name=field("昵称","title",form.name||"");
  const about=field("你们的故事（选填）","background",form.background||"");
  const traits=field("性格印象（选填）","impression",form.impression||"");
  intakeDialog("填写资料",[steps(0),name,about,traits,p("昵称会用在档案和对话中。账号只在本机显示。")],[
    button("取消",()=>cancelDialog()),primary("下一步",()=>{
      const name=$("title").value.trim();
      if(!name)return inform("给这个角色起个昵称吧。");
      form.name=name;
      form.background=$("background").value.trim();
      form.impression=$("impression").value.trim();
      materials(form);
    },"next-basic")
  ]);
  $("title").placeholder="昵称或代号都可以";
  $("background").placeholder="比如，在大学认识，一起住过两年";
  $("impression").placeholder="比如，说话简短，喜欢用冷笑话逗人";
  $("title").maxLength=100;
  $("background").maxLength=$("impression").maxLength=2000;
  $("title").focus();
}
const sourceNames={paste:"输入或粘贴",wechat:"微信导出",qq:"QQ 导出",notes:"文本笔记",pdf:"文字 PDF",photo:"照片拍摄时间"};
function materials(form){
  const source=select("资料来源","source",sourceNames,"paste");
  const file=field("本地文件","file","","file");
  const fileHint=el("small");
  file.append(fileHint);
  const target=field("对方在导出文件中的完整昵称或标识","target","","text","仅提取前 50 条匹配的消息，请核对重名情况。");
  const note=field("回忆片段（选填）","notes",form.paste||"","textarea");
  const summary=el("div","summary");
  summary.append(el("strong","",form.name));
  for(const item of [form.background,form.impression])if(item)summary.append(p(item));
  const clips=el("div","clips"),counter=el("small","counter");
  form.clips??=[];
  function collect(){
    form.paste=$("notes").value.trim();
    const parts=form.clips.filter(c=>c.text.trim());
    form.notes=[form.paste,...parts.map(c=>c.text.trim())].filter(Boolean).join("\n\n");
    form.sources=[...new Set([...(form.paste?["paste"]:[]),...parts.map(c=>c.kind)])];
    const size=Array.from([form.background&&"基本信息\n"+form.background,
      form.impression&&"性格印象（用户描述）\n"+form.impression,
      form.notes&&(form.background||form.impression?"导入资料\n":"")+form.notes].filter(Boolean).join("\n\n")).length;
    counter.textContent="合计 "+size.toLocaleString("zh-CN")+" / 24,000 字符";
    return size;
  }
  function drawClips(){
    clips.replaceChildren();
    for(const [index,clip] of form.clips.entries()){
      const block=el("div","clip");
      const title=sourceNames[clip.kind]+" · 片段 "+(index+1);
      const label=field(title,"clip-"+index,clip.text,"textarea");
      const input=label.querySelector("textarea");
      input.rows=3;
      input.oninput=()=>{clip.text=input.value;collect();};
      block.append(label,button("移除",()=>{
        form.clips.splice(index,1);
        drawClips();
      },"remove-clip"));
      clips.append(block);
    }
    collect();
  }
  const readFile=button("加入片段",()=>run(async()=>{
    if(form.clips.length>=24)throw Error("已加入 24 份资料，请先移除不需要的片段。");
    const kind=$("source").value;
    const selection=$("file").files[0];
    const data=await fileData(selection);
    const payload={kind,filename:selection.name,data,target:target.hidden?"":$("target").value.trim()};
    const result=await api("import",payload);
    form.clips.push({kind,text:result.material});
    $("file").value="";
    drawClips();
  },"读取中…",readFile),"secondary","append-source");
  const proceed=manual=>run(async()=>{
    if($("file").files.length)throw Error("请先点「加入片段」，或取消选择文件。");
    if(collect()>24000)throw Error("总长度超出 24,000 字符，请精简后重试。");
    const draft=await api("intake",{name:form.name,slug:form.slug,background:form.background,
      impression:form.impression,material:form.notes,sources:form.sources});
    if(manual||!draft.material)return editDraft(form,form.edited||draft,()=>materials(form),true);
    reviewMaterial(form,draft);
  },"整理中…",manual?write:null);
  const write=button(form.edited?"继续编辑草稿":"直接手写",()=>proceed(true),"secondary","write-profile");
  intakeDialog("添加资料",[steps(1),summary,source,file,target,readFile,clips,note,counter,
    p("只在本机整理。可跳过资料，或手写档案，全程无需调用模型。")],[
    button("上一步",()=>{collect();basics(form);},"plain","back-to-basics"),
    write,primary("下一步",()=>proceed(false),"preview-source")
  ]);
  $("notes").placeholder="常说的话、一起去过的地方，或粘贴一段社交动态……";
  $("notes").oninput=collect;
  $("source").onchange=()=>{
    const kind=$("source").value;
    file.hidden=readFile.hidden=kind==="paste";
    target.hidden=kind!=="wechat"&&kind!=="qq";
    fileHint.textContent="每份不超过 8 MiB。"+(({
      photo:"只提取原始拍摄时间，不保留图片和位置。",
      pdf:"最多 50 页。扫描件请改为粘贴文字。",
      wechat:"支持 TXT、CSV、HTML、JSON 和未加密 SQLite 导出。",
      qq:"支持 TXT、MHT 和 MHTML。",
      notes:"支持 TXT 和 Markdown。"
    })[kind]||"");
    $("file").accept=({wechat:".txt,.csv,.html,.htm,.json,.db,.sqlite",qq:".txt,.mht,.mhtml",
      notes:".txt,.md",pdf:".pdf",photo:".jpg,.jpeg,.png,.webp"})[kind]||"";
    $("file").value="";
  };
  $("source").onchange();
  drawClips();
}
function reviewMaterial(form,draft){
  // Never reconstruct a redacted prompt when navigating back through the wizard.
  if(!form.review||form.review.text===form.review.original)
    form.review={original:draft.material,text:draft.material};
  const changed=draft.material!==form.review.original;
  const material=field("发给模型的资料","material",form.review.text,"textarea","仅发送昵称、下方文字和分析模板。可在此删除不希望分享的内容。");
  const notice=config?serviceNotice():p("可以手写档案，也可以配置模型后再生成。");
  const remember=()=>{form.review.text=$("material").value;};
  const back=()=>reviewMaterial(form,draft);
  const replace=button("用更新后的资料替换审核稿",()=>{
    form.review=null;back();
  },"secondary","reload-material");
  const warning=p("基础资料有改动。下方仍保留你核对过的版本。替换后，请重新检查隐私内容。");
  warning.hidden=replace.hidden=!changed;
  intakeDialog("核对资料",[steps(1),p("昵称 · "+form.name),warning,replace,material,notice,p("请只分享有权使用的内容。云端生成可能计费。")],[
    button("上一步",()=>{remember();materials(form);},"plain","back-to-sources"),
    button(form.edited?"继续编辑草稿":"手动填写",()=>{
      remember();editDraft(form,form.edited||draft,back,true);
    },"secondary","manual-draft"),
    primary(!config?"设置模型":form.edited?"重新发送并生成":"确认发送并生成",()=>{
      remember();
      if (!config) return settings(back,back);
      const material=form.review.text.trim();
      if(!material)return inform("请填写要分析的资料，或选择手动填写。");
      if(Array.from(material).length>24000)return inform("请将发送内容精简到 24,000 字符以内。");
      run(async()=>{
        const response=await api("generate",{name:form.name,slug:form.slug,material,config,confirmed:true});
        form.edited=response;
        editDraft(form,response,back);
      },"生成中…");
    },"generate")
  ]);
  $("material").rows=7;
}
function editDraft(form,draft,back,manual=false){
  const memory=field("关系记忆","memory",draft.memory,"textarea");
  const persona=field("人物性格","persona",draft.persona,"textarea");
  const reference=el("details","source-reference");
  reference.hidden=!manual||!form.notes;
  reference.append(el("summary","","对照片段（不会自动写入档案）"),el("div","copy",form.notes));
  const metadata=el("details","summary");
  metadata.open=!!(form.background||form.impression||form.sources.length);
  const localBackground=field("关系背景","local-background",form.local?.background??form.background);
  const localImpression=field("性格印象","local-impression",form.local?.impression??form.impression);
  const origins=el("label","remember");
  const record=el("input");
  record.id="keep-sources";record.type="checkbox";record.checked=form.local?.keep??true;
  origins.hidden=!form.sources.length;
  origins.append(record,el("span","","记录来源类型 · "+form.sources.map(x=>sourceNames[x]).join("、")));
  metadata.append(el("summary","","本机档案附加信息（可清空）"),localBackground,localImpression,origins,
    p("以上字段单独保存在本机。清空后请同时检查两份文稿中是否还有相同内容。"));
  function readDraft(){
    form.edited={memory:$("memory").value,persona:$("persona").value};
    form.local={background:$("local-background").value.trim(),impression:$("local-impression").value.trim(),
      keep:record.checked};
  }
  intakeDialog("确认人物档案",[steps(2),p("昵称 · "+form.name),reference,memory,persona,metadata,
    p("确认后在本机生成 Skill。以上两份文稿将用于模拟对话，导入的原文件不会复制到档案中。")],[
    button("上一步",()=>{readDraft();back();},"plain","back-from-draft"),
    primary("确认保存",()=>run(async()=>{
      readDraft();
      const result=await api("save",{slug:form.slug,name:form.name,background:form.local.background,
        impression:form.local.impression,sources:form.local.keep?form.sources:[],...form.edited,confirmed:true});
      for(const t of session(current.profile).byMode.values()){t.context=[];t.revision="";}
      closeDialog(); $("search").value=""; await load(result.slug); inform("已保存角色资料。");
    },"正在保存…"),"save-profile")
  ]);
  $("memory").maxLength=$("persona").maxLength=12000;
  $("local-background").maxLength=$("local-impression").maxLength=2000;
}
$("new").onclick=addPerson;
async function start(){
  try{useSettings(await api("settings"));}
  catch(err){inform(err.message);}
  await load();
}
start().catch(err=>inform(err.message));
