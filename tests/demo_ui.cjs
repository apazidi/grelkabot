// Headless unit test of the demo state machine. No browser or npm packages required.
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const vm = require("node:vm");
const html=readFileSync(join(__dirname,"..","Grelka-demo.html"),"utf8");
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.textContent="";this.checked=false;}
  append(node){this.children.push(node);if(node.tag==="textarea")node.value=node.textContent;}
  replaceChildren(){this.children=[];}
  setAttribute(){}
  focus(){}
  getBoundingClientRect(){return {top:1}}
  list(){return [this,...this.children.flatMap(c=>c.list())]}
}
const ids=Object.fromEntries(["reset","mode","roles","view"].map(id=>[id,new Element(id)]));
ids.mode.value="instant";
const document={getElementById:id=>ids[id],createElement:t=>new Element(t)};
vm.runInNewContext(html.split("<script>")[1].split("</script>")[0],{document});
const click=s=>{
  const b=ids.view.list().find(n=>n.tag==="button"&&n.textContent.includes(s));
  assert.ok(b&&!b.disabled,s);
  b.onclick();
};
const text=()=>ids.view.list().map(n=>n.textContent).join(" ");
click("Показать двум");
assert.match(text(),/Аня/);
click("Котик");assert.match(text(),/гордится/);
click("Открыть чат");
const field=ids.view.list().find(n=>n.tag==="textarea");
field.value="Отличная новость!";field.oninput();click("Ответить автору");
assert.match(text(),/Миша Отличная новость/);
ids.reset.onclick();ids.mode.value="batch";ids.mode.onchange();
click("Показать двум");click("Лучик");assert.doesNotMatch(text(),/Лови лучик/);
click("Проверить таймаут");assert.match(text(),/Лови лучик/);
ids.reset.onclick();const chk=ids.view.list().find(n=>n.tag==="input");
chk.checked=true;chk.onchange();click("Показать двум");
assert.ok(!ids.view.list().find(n=>n.tag==="textarea"));
click("Пропустить");click("Открыть чат");click("Пропустить");assert.match(text(),/не было/);
console.log("OK · instant, batch timeout, quick-only, skip, reset");
