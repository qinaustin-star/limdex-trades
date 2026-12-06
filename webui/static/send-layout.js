(function(){
  'use strict';
  function desktop(){document.documentElement.dataset.desktop=String(Boolean(window.pywebview?.api));}
  desktop();window.addEventListener('pywebviewready',desktop);
  const wide=window.matchMedia('(min-width:900px)'),options=$('sendOptions'),toolbar=document.querySelector('.send-toolbar'),title=document.querySelector('.send-title');
  function layout(){
    if(wide.matches)title.insertBefore(toolbar,options);
    else title.after(toolbar);
    options.open=false;
  }
  layout();wide.addEventListener('change',layout);
  const menus=[$('appMenu'),$('sendOptions')];
  document.addEventListener('pointerdown',event=>{for(const menu of menus)if(!menu.contains(event.target))menu.open=false;});
  document.addEventListener('keydown',event=>{
    if(event.key!=='Escape')return;
    for(const menu of menus)if(menu.open){menu.open=false;menu.querySelector('summary').focus();event.preventDefault();}
  });
  $('appMenu').addEventListener('click',event=>{if(event.target.closest('button'))$('appMenu').open=false;});
})();
