'use client';
export const analyticsEnabled=!!process.env.NEXT_PUBLIC_POSTHOG_KEY;
export async function track(event,properties={}){
 if(!analyticsEnabled)return false;
 try{
  let id=localStorage.getItem('map-id');
  if(!id){id=crypto.randomUUID();localStorage.setItem('map-id',id)}
  const host=(process.env.NEXT_PUBLIC_POSTHOG_HOST||'https://us.i.posthog.com').replace(/\/$/,'');
  const response=await fetch(host+'/capture/',{method:'POST',headers:{'Content-Type':'application/json'},keepalive:true,body:JSON.stringify({api_key:process.env.NEXT_PUBLIC_POSTHOG_KEY,event,properties:{distinct_id:id,app_version:'v10',...properties}})});
  return response.ok;
 }catch{return false}
}
export function visit(){
 const q=new URLSearchParams(location.search);
 let referrer='';try{referrer=new URL(document.referrer).hostname}catch{}
 const props={referrer_host:referrer,page_path:location.pathname};
 for(const k of ['utm_source','utm_medium','utm_campaign'])if(q.has(k))props[k]=q.get(k).slice(0,150);
 track('app_visited',props);
}
