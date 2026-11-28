// Screenshot every dashboard view (needs the stack running with data, and Node Playwright).
//   node scripts/screenshots.js docs/p1/screenshots 2
const { chromium } = require('playwright');
const views=["Global overview","Site monitoring","Cooling intelligence","Incident centre","Research and evaluation","Pipeline monitoring"];
(async()=>{
  const out=process.argv[2]||"docs/p1/screenshots", scale=parseInt(process.argv[3]||"2");
  require("fs").mkdirSync(out,{recursive:true});
  const b=await chromium.launch(); const pg=await b.newPage({viewport:{width:1500,height:1100}, deviceScaleFactor:scale});
  await pg.goto(process.env.AQUAOPS_DASHBOARD_URL||"http://localhost:8501"); await pg.waitForTimeout(6000);
  for (let i=0;i<views.length;i++){ const v=views[i];
    await pg.getByText(v,{exact:true}).first().click(); await pg.waitForTimeout(6000);
    const errs=await pg.locator("[data-testid=stException], [data-testid=stAlertContentError]").allInnerTexts();
    console.log(v, errs.length?"ERRORS: "+errs.slice(0,2).join(" | ").slice(0,600):"ok");
    await pg.screenshot({path:`${out}/${String(i+1).padStart(2,"0")}_${v.toLowerCase().replaceAll(" ","_")}.png`, fullPage:true});
  }
  await b.close();})();
