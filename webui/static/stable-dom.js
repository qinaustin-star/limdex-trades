/* Update item views without replacing unchanged, already decoded images. */
(function(root){
  "use strict";
  function key(node){
    if(node.nodeType !== 1) return null;
    for(const name of ["id","data-render-key","data-ccid","data-asset","data-guild-id","data-user-id"]){
      const value=node.getAttribute(name);
      if(value) return node.tagName+":"+name+":"+value;
    }
    return node.tagName === "IMG" ? "IMG:"+(node.getAttribute("src")||"") : null;
  }
  function compatible(a,b){
    return a.nodeType === b.nodeType && (a.nodeType !== 1 ||
      (a.tagName === b.tagName && a.namespaceURI === b.namespaceURI));
  }
  function update(current,next){
    if(current.nodeType !== 1){
      if(current.nodeValue !== next.nodeValue) current.nodeValue=next.nodeValue;
      return;
    }
    const sameImage=current.tagName === "IMG" && current.getAttribute("src") === next.getAttribute("src");
    if(sameImage){
      for(const state of ["on","imgfail"]){
        if(current.classList.contains(state)) next.classList.add(state);
      }
    }
    for(const attr of [...current.attributes]){
      if(!next.hasAttribute(attr.name)) current.removeAttribute(attr.name);
    }
    for(const attr of [...next.attributes]){
      if(current.getAttribute(attr.name) !== attr.value) current.setAttribute(attr.name,attr.value);
    }
    children(current,next);
    if(current.tagName === "INPUT"){
      if(next.hasAttribute("value") && current.value !== next.value) current.value=next.value;
      if(current.type === "checkbox" || current.type === "radio") current.checked=next.checked;
    }else if(current.tagName === "TEXTAREA" && current.value !== next.value){
      current.value=next.value;
    }
  }
  function children(parent,next){
    const available=new Map();
    for(const node of parent.childNodes){
      const id=key(node);
      if(id){if(!available.has(id)) available.set(id,[]);available.get(id).push(node);}
    }
    let cursor=parent.firstChild;
    for(const desired of [...next.childNodes]){
      const id=key(desired);
      let current=id ? available.get(id)?.shift() :
        (cursor && !key(cursor) && compatible(cursor,desired) ? cursor : null);
      if(current && !compatible(current,desired)) current=null;
      if(current){
        if(current !== cursor) parent.insertBefore(current,cursor);
        update(current,desired);
      }else{
        current=desired.cloneNode(true);
        parent.insertBefore(current,cursor);
      }
      cursor=current.nextSibling;
    }
    while(cursor){const nextNode=cursor.nextSibling;cursor.remove();cursor=nextNode;}
    // A retained image will not fire load again. Keep its fallback hidden too.
    const loaded=[...parent.children].some(el=>el.tagName === "IMG" && el.classList.contains("on"));
    if(loaded){
      for(const el of parent.children) if(el.classList.contains("ph")) el.style.display="none";
    }
  }
  function render(host,html){
    const template=host.ownerDocument.createElement("template");
    template.innerHTML=String(html);
    children(host,template.content);
    return html;
  }
  const api={render};
  root.StableDOM=api;
  if(typeof module === "object" && module.exports) module.exports=api;
})(typeof globalThis !== "undefined" ? globalThis : this);
