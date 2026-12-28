export const BOOT_TEXT = `try{if(parent!==window)if(parent.document.documentElement.getAttribute("data-theme")!=="light")document.documentElement.setAttribute("data-theme","dark")}catch(e){}`;

export const isBoot = (el) => el.localName === "script" && !el.attributes.length && el.textContent === BOOT_TEXT && el.parentNode?.localName === "head";
