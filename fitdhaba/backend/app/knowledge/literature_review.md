# Literature review: evidence behind FitDhaba

## Why an Indian-first tracker
The ICMR-INDIAB national study (Anjana et al., Lancet Diabetes & Endocrinology, 2023) estimated that about 11.4% of Indian adults have diabetes, 15.3% prediabetes, 35.5% hypertension, 28.6% generalised obesity and 39.5% abdominal obesity. NFHS-5 (2019-21) found anaemia in about 57% of women aged 15-49. Most global tracking apps rely on Western food databases and portion sizes, so Indian home-cooked dishes such as dal, sabzi, roti and regional preparations are poorly represented. FitDhaba therefore uses Indian food composition data, household measures (katori, roti, glass) and condition-aware targets.

## Food composition data
The Indian Food Composition Tables (IFCT 2017, Longvah et al., ICMR-National Institute of Nutrition) are the reference for raw Indian foods. FitDhaba's home-cooked dataset gives nutrients per 100 g of over 1,000 cooked recipes (energy, macronutrients, free sugar, fibre, sodium, calcium, iron, vitamin C and folate). Packaged foods come from product labels, which under the FSSAI Labelling and Display Regulations 2020 must declare energy, protein, carbohydrate, total sugars, added sugars, total fat, saturated and trans fat, and sodium; fibre, calcium and iron are often not declared, so a zero on a label usually means "not reported", not "absent".

## Data cleaning approach
Following the project's analysis notebook: label numbers are parsed defensively ("7,65" means 7.65, "<1" is treated as 1), energy values whose ratio to the Atwater estimate (4 x carbohydrate + 4 x protein + 9 x fat) is near 4.184 are converted from kJ to kcal, packaged values are normalised to per 100 g, and physically impossible rows (over 900 kcal per 100 g, macronutrients summing to more than 100 g, sugar greater than carbohydrate) are removed. About 35 soups and pulaos reporting 3,000-14,000 mg sodium per 100 g (saltier than seawater) have sodium blanked as data errors.

## Energy requirements
Basal metabolic rate is estimated with the Mifflin-St Jeor equation (1990), which validation studies found the most accurate of the common predictive equations for non-obese and obese adults. Total energy expenditure multiplies BMR by an activity factor (1.2 sedentary to 1.9 very active). A deficit of roughly 7,700 kcal corresponds to about 1 kg of body fat, so 0.25, 0.5 and 0.75 kg per week correspond to daily deficits of about 275, 550 and 825 kcal. Minimum intakes of 1,200 kcal (women) and 1,500 kcal (men) avoid very-low-calorie diets without medical supervision.

## Macronutrients and micronutrients
ICMR-NIN Nutrient Requirements for Indians (2020) set the protein RDA at 0.83 g per kg body weight for adults. Higher intakes of 1.2-1.6 g/kg help preserve lean mass during weight loss, and 1.6-2.2 g/kg supports muscle gain with resistance training. Protein is restricted to around 0.6-0.8 g/kg in non-dialysis chronic kidney disease. The ICMR-NIN Dietary Guidelines for Indians (2024) recommend limiting fat to under 30% of energy, emphasising whole grains, millets, pulses, vegetables and fruit, and keeping added sugar under 5% of energy (about 25 g). The iron RDA is 29 mg/day for adult women and 17 mg/day for men; calcium is 1,000 mg/day for adults (1,200 mg after menopause).

## Sodium and sugar
WHO recommends less than 2,000 mg sodium (5 g salt) per day for adults, and less than 1,500 mg is commonly advised for hypertension, heart disease and kidney disease. WHO recommends free sugars below 10% of energy, ideally below 5%. FitDhaba flags foods using the UK Food Standards Agency front-of-pack thresholds per 100 g: high fat over 17.5 g, high sugar over 22.5 g, high salt over 1.5 g (about 600 mg sodium). India's FSSAI has proposed similar "high in fat, sugar, salt" labelling.

## Body weight and BMI for Indians
A WHO expert consultation (Lancet, 2004) noted that Asian populations have higher diabetes and cardiovascular risk at lower BMI. Indian consensus guidelines (Misra et al., 2009) use BMI 23-24.9 as overweight and 25 or more as obese, and waist circumference of 90 cm or more for men and 80 cm or more for women as abdominal obesity. FitDhaba uses these Asian-Indian cut-offs.

## Glycaemic index
Low glycaemic index foods (55 or less), such as most dals and legumes, whole millets (ragi, jowar, bajra), oats, curd and sprouts, raise blood glucose more slowly than high-GI foods such as white bread, puffed rice, cornflakes, sweets and polished white rice eaten alone (International Tables of Glycemic Index, Atkinson et al.). Pairing carbohydrates with protein, fat and fibre lowers the glycaemic response of a whole Indian meal. FitDhaba's glycaemic band is an estimate from composition and ingredients, not a measured GI.

## Physical activity
WHO 2020 guidelines recommend 150-300 minutes of moderate or 75-150 minutes of vigorous aerobic activity per week plus muscle strengthening on two or more days. Calories burned are estimated with MET values from the Compendium of Physical Activities: calories = MET x 3.5 x body weight (kg) / 200 x minutes. For example brisk walking is about 4.3 MET, jogging 7, cycling 7.5, yoga 2.5, strength training 5 and skipping rope 11.

## Meal planning approach
Indian meals are built as combinations rather than single foods: a staple (roti, rice, millet), a protein dish (dal, legumes, paneer, egg, chicken or fish), a vegetable (sabzi) and often curd or salad. The ICMR-NIN "My Plate for the Day" suggests about half the plate as vegetables and fruit, a quarter cereals and millets, and the rest pulses, eggs, meat or dairy, with nuts and seeds in small amounts. FitDhaba's planner composes meals this way, scales portions in household measures to each meal's calorie budget, filters by diet (vegan, vegetarian, eggetarian, non-vegetarian, Jain) and health condition, and tops up protein when a day falls short.

## Retrieval-augmented generation and agents
Retrieval-augmented generation (Lewis et al., 2020) grounds a language model's answers in retrieved documents, reducing unsupported claims. FitDhaba retrieves from two vector collections (foods and curated guidance) and uses a LangGraph agent that plans tool calls (food search, logging, progress, meal planning) in a loop until it can answer, following the ReAct pattern of interleaving reasoning and actions (Yao et al., 2023).
