// node tests/units.test.mjs
import { showIngredient as show, showNumber as num, ingredientsInStep as usedIn, splitTimes as withTimes, convertTemperatures as temps, shortName } from '../app/static/js/units.js'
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
const ing=[i(1.5,'lb','','chicken thighs','chicken'),i(.5,'cup','','chicken broth',null),i(1,'can','','canned tomatoes','tomato'),i(2,'','','lime','lime'),i(1,'tbsp','','olive oil',null),i(1,'tsp','','black pepper',null),i(1,'','','bell pepper','bell pepper'),i(2,'cup','','all-purpose flour',null)]
const U=(s)=>usedIn(s,ing).map(x=>x.food)
assert.deepEqual(U('Add the tomatoes and chicken broth.'),['chicken broth','canned tomatoes']); assert.deepEqual(U('Fill with chicken. Serve with limes.'),['chicken thighs','lime']); assert.deepEqual(U('Fold in the flour'),['all-purpose flour']); assert.deepEqual(U('Season with pepper'),[]); assert.deepEqual(U('Fry the chicken in oil, pour in broth'),['chicken thighs','chicken broth','olive oil'])
assert.equal(shortName(ing[3]),'limes')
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
console.log('units ok')
