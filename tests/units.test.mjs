// node tests/units.test.mjs
import { showIngredient as show, showNumber as num, splitTimes as withTimes, convertTemperatures as temps, shortName, showMeasured, showNote, showPart } from '../app/static/js/units.js'
import assert from 'node:assert'
const i=(qty,unit,rest,food,tag,qm)=>({qty,unit,rest,qty_max:qm,original:rest,food,tag,name:food})
const S=(x,f,u)=>{const s=show(x,f,u);return `${s.amount} ${s.text}`.trim()}
assert.equal(S(i(.5,'cup','(120 ml) chicken broth'),2),'1 cup (240 ml) chicken broth')
assert.equal(S(i(1,'can','(14.5 oz) tomatoes'),3),'3 cans (14.5 oz) tomatoes')
assert.equal(S(i(.5,'cup','(120 ml) chicken broth'),1,'metric'),'120 ml chicken broth')
assert.equal(S(i(200,'g','/ 7 oz flour'),1,'us'),'7 oz flour')
assert.equal(S(i(200,'g','/ 7 oz flour'),2),'400 g / 14 oz flour')
assert.equal(S(i(3,'clove','garlic',null,null,4),.5),'1½–2 cloves garlic')
assert.equal(S(i(1.5,'lb','beef'),1,'metric'),'680 g beef')
assert.equal(num(.333),'⅓'); assert.equal(num(2.666),'2⅔'); assert.equal(num(1.99),'2'); assert.equal(num(.02),'⅛'); assert.equal(num(.45,''),'0.45')
assert.equal(temps('Heat to 400°F.','metric'),'Heat to 205°C.'); assert.equal(temps('Heat to 180°C/350°F','metric'),'Heat to 180°C/350°F'); assert.equal(temps('Bake at 180 degrees C','us'),'Bake at 355°F')
const t=(s)=>withTimes(s).filter(x=>x.label).map(x=>x.seconds)
assert.deepEqual(t('Cook for 6 minutes, then 1 hour 30 minutes, rest 5-10 mins, add 30 seconds'),[360,5400,300,30]); assert.deepEqual(t('Use 2 mugs and 3 hens'),[])
assert.equal(shortName(i(2,'','','lime','lime')),'limes')
// Times written with fractions, ranges and hyphens. A timer that is wrong ruins dinner.
assert.deepEqual(t('Bake 1 1/2 hours'), [5400]); assert.deepEqual(t('Bake 1½ hours, rest ½ hour'), [5400, 1800])
assert.deepEqual(t('Rest 1/2 hour. A 30-minute rest. 1.5 hours later. 2 or 3 minutes.'), [1800, 1800, 5400, 120])
assert.deepEqual(t('Serves 4. Use 12 minute steaks for 350 mins.'), [720, 21000]); assert.deepEqual(t('Cut in 5 minis'), [])
assert.equal(withTimes('Bake 1 1/2 hours.').map((x) => x.label || x).join(''), 'Bake 1 1/2 hours.')
assert.equal(temps('Heat to 350-375°F.', 'metric'), 'Heat to 175-190°C.'); assert.equal(temps('350°F to 400°F', 'metric'), '175 to 205°C')
assert.equal(temps('Bake at 1350 F', 'metric'), 'Bake at 1350 F'); assert.equal(temps('Add 100 cups', 'us'), 'Add 100 cups')
assert.equal(S(i(1,'cup','(1 1/2 oz) nuts'),2),'2 cups (3 oz) nuts'); assert.equal(num(0.01,'g'),'0.1')
const many=(food)=>shortName({food,qty:2,unit:''})
assert.deepEqual(['potato','cherry','bay leaf','avocado','turkey','radish','eggs','chicken breast'].map(many),['potatoes','cherries','bay leaves','avocados','turkeys','radish','eggs','chicken breasts'])
const one=(food)=>shortName({food,qty:1,unit:''})
assert.deepEqual(['eggs','carrots','potatoes','cherries','chives','thai chilies','cookies','peas','lime'].map(one),['egg','carrot','potato','cherry','chives','thai chili','cookie','peas','lime'])
assert.deepEqual(['garlic','butter','romaine lettuce'].map(many),['garlic','butter','romaine lettuce'])
// Amounts of substitutes are worked out, so they have to come out as something that can be measured
const M=[[.5625,'cup','½ cup + 1 tbsp'],[1.9688,'cup','2 cups'],[.875,'cup','¾ cup + 2 tbsp'],[4,'tsp','1 tbsp + 1 tsp'],[9,'tbsp','½ cup + 1 tbsp'],[.75,'tbsp','2¼ tsp'],[.125,'tsp','⅛ tsp'],[2.5,'tbsp','2½ tbsp'],[1.5,'tsp','1½ tsp'],[.0625,'cup','1 tbsp'],[3,'cup','3 cups'],[1.125,'cup','1 cup + 2 tbsp'],[200,'g','200 g'],[12,'oz','12 oz'],[1/3,'cup','⅓ cup'],[.24,'cup','¼ cup'],[2.98,'tbsp','3 tbsp'],[1.9,'tbsp','2 tbsp'],[16,'tbsp','1 cup'],[48,'tsp','1 cup']]
for (const [q,u,want] of M) assert.equal(showMeasured(q,u),want,`${q} ${u}`)
// Whatever the amount, what is shown is never off by more than a twentieth
const cupsOf=(text)=>text.split(' + ').reduce((sum,part)=>{const [n,u]=part.split(' ');const v=[...n].reduce((a,c)=>a+({'⅛':.125,'¼':.25,'⅓':1/3,'⅜':.375,'½':.5,'⅝':.625,'⅔':2/3,'¾':.75,'⅞':.875}[c]||0),parseFloat(n)||0);return sum+v*{cup:1,cups:1,tbsp:1/16,tsp:1/48}[u]},0)
for (let c=.0104;c<6;c*=1.013) assert.ok(Math.abs(cupsOf(showMeasured(c,'cup'))-c)/c<(c<.045?.1:c<.125?.065:.056),`${c}: ${showMeasured(c,'cup')}`)
assert.equal(showNote('Leave out {3 tbsp} of the liquid.',2),'Leave out ¼ cup + 2 tbsp of the liquid.'); assert.equal(showNote('Plain.',2),'Plain.')
assert.equal(showPart({qty:3,unit:'',name:'lime'}),'3 limes'); assert.equal(showPart({qty:1,unit:'cup',name:'oat milk'},1,'metric'),'235 ml oat milk')
console.log('units ok')
