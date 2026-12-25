const $=id=>document.getElementById(id);
const messages=$("messages"), form=$("chatForm"), prompt=$("prompt"), send=$("send");
function addBubble(text,kind){const el=document.createElement("div");el.className=`bubble ${kind}`;el.textContent=text;messages.appendChild(el);messages.scrollTop=messages.scrollHeight;return el}
form.addEventListener("submit",async e=>{
 e.preventDefault();const message=prompt.value.trim();if(!message)return;
 addBubble(message,"user");prompt.value="";send.disabled=true;send.textContent="...";
 const waiting=addBubble("جاري المعالجة...","bot");
 try{
  const res=await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({message,use_search:$("searchMode").checked})});
  const data=await res.json();if(!res.ok)throw new Error(data.detail||"حدث خطأ");
  waiting.textContent=data.answer||"لم تصل إجابة.";
  const meta=document.createElement("div");meta.className="hint";meta.textContent=`Engine: ${data.engine} · Model: ${data.model}`;waiting.appendChild(meta);
  if(data.sources?.length){const box=document.createElement("div");box.className="sources";box.textContent="المصادر:";data.sources.forEach(s=>{if(!s.url)return;const a=document.createElement("a");a.href=s.url;a.target="_blank";a.rel="noopener noreferrer";a.textContent=s.title||s.url;box.appendChild(a)});waiting.appendChild(box)}
 }catch(err){waiting.textContent=`تعذر إكمال الطلب: ${err.message}`}
 finally{send.disabled=false;send.textContent="إرسال ←";prompt.focus()}
});
$("clear").addEventListener("click",()=>{messages.replaceChildren();addBubble("تم مسح المحادثة. اكتب سؤالك للبدء.","bot")});
