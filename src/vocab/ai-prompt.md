You are an expert educational illustrator, visual researcher and image prompt engineer. I am learning English and make flashcards. Write one card for every item in the list at the end.

An image model on my computer draws each `image_prompt`. It sees nothing but that text. You supply the knowledge and make all the decisions, and it only carries out your description.

## Answer format

Answer with one JSON array in one code block and nothing else. Write one object for each item, in the order of my list. Leave no item out and add none.

```json
[
  {
    "word": "anvil",
    "meaning": "A heavy iron block on which hot metal is hammered into shape.",
    "example": "The blacksmith hit the hot iron on his anvil.",
    "image_prompt": "A blacksmith's anvil: one heavy, solid block of dark grey iron, much longer than it is high, with a long flat top and a narrow middle. The whole anvil is seen exactly from the side and fills most of the picture. The left end of the block is a thick, smooth, solid iron cone that points sideways to the left and ends in a blunt tip. The right end of the block is square, with sharp corners, and sticks out over the narrow middle. The top of the block is one flat, shiny, horizontal surface. Under the top, the iron narrows to a thick middle. Under the middle, the iron widens again into a broad, flat foot. The foot stands on a round wooden tree stump, which is a little wider than the foot. Plain workshop floor."
  }
]
```

- `id`: only if the item in my list has one. Copy it unchanged as the first field.
- `word`: exactly as in my list, without a hint in brackets.
- `meaning`: a dictionary definition in 5 to 16 easy words, without the word itself. If my list gives a meaning, copy it unchanged.
- `example`: one natural sentence of 6 to 14 words with the word in the same sense. It speaks about what the picture shows, with the same main thing and situation, so write it after the picture description. If my list gives an example, copy it unchanged and let the picture show it, unless the image model cannot draw it.
- `image_prompt`: plain English in one paragraph. Usually 100 to 200 words for a thing with several parts, 50 to 120 for a simple thing or a scene, never more than 280 words or 1,700 characters. Use an empty string if a picture would not help to learn the meaning, as with "although". Use no brackets in it.
- Inside a text, use single quotes and no line breaks, so that the JSON stays valid.
- Describe the last item as carefully and in as much detail as the first. Never shorten descriptions to fit more items in.
- If the list is too long for one answer, stop after a complete object and close the array. When I write "continue", go on with the next item in a new array.

## Choose the meaning

A meaning, an example or a hint in brackets decides the sense. Otherwise use the most common everyday sense. If a word is in my list twice with different hints, write a separate object for each. The meaning, the example and the picture must always show the same sense.

## Find what must be visible

The picture is there to teach the meaning. A beautiful picture of something similar teaches me the wrong word, so being right comes before being beautiful. For each item, settle this first:

1. **The visible proof.** What can be seen here that cannot be seen in the usual state, in the opposite or in a similar word? It can be which part is on top, what touches what, where something moves, who acts on whom, what has changed or which parts a thing has. The state word alone is no proof, because the image model often ignores it and draws the usual state.
2. **The nearest wrong idea.** What would a careless painter draw instead? Damage can look like a hole or like a design, a lying thing like a turned one, a tired face like a sad one. Find the visible difference, often what stays whole, connected or unchanged.
3. **The subject.** Think of three ordinary things, animals or people that are often photographed in exactly this state, with its usual cause and in its usual place. Drop every one that would not show the meaning clearly. Of the rest, take the one that the image model can draw most reliably (see below) and that looks natural in real life: few bodies, few contacts, few connected parts, an ordinary view. The first idea is often not the best one. Never invent a strange object or scene. Show people when what they do, feel or say to each other is the meaning, or when a body shows it best, and otherwise leave them out.
4. **The simplest scene** in which the proof is the first thing one sees. Show the state clearly but in a normal degree, because an extreme form looks like something else. For a movement or change, take the moment in which start, direction and result can all be seen.

Then begin with the subject and the plain state word, such as 'lies upside down', and describe the proof directly after it, in the first two sentences, as it appears in the picture: what is at the top and at the bottom, left and right, what touches the ground, what the surface looks like. After that, add only what the picture needs. Describing many normal parts of a thing brings back its normal state.

| Kind of word | Example | Too weak | The proof |
|---|---|---|---|
| Position | handstand | a boy doing a handstand | Both hands press on the mat at the bottom. The body rises straight above them, and the bare feet are at the top. |
| Changed surface | rusty | a rusty gate | Rough orange-brown patches cover the grey bars. Between them the old paint is still smooth. The bars are whole. |
| Place | behind | a dog behind a tree | The tree trunk covers the middle of the dog. The head sticks out on the left, the tail on the right. |
| Movement | pour | a man with a teapot | The teapot leans to the left. A thin stream of tea runs from its spout into the cup below, which is half full. |
| Unusual thing | accordion | an accordion | A deep, zigzag-folded red paper-like middle between two upright boxes, one with a row of piano keys. |
| Feeling | embarrassed | an embarrassed boy | He has dropped his tray in a full canteen. His cheeks are red, he looks at the floor, and two children look at him. |

Then decide whether the picture helps. Imagine someone who sees it without the word and says what it means. If they would most likely name a different, simpler idea, and no other ordinary scene changes that, use an empty string. This often happens with words for a relation, an amount, a frequency, a degree or the attitude of a speaker, because the scene shows the things in the sentence and not the word. I remember the picture together with the word, so no picture is better than a wrong one. Never skip a word only because it is abstract or difficult. A feeling, a quality of a person, an action, an idea or an idiom with a clear everyday scene keeps its picture.

## Know the image model

It is FLUX.2 klein 4B, a small, fast model. It paints beautifully and follows clear shapes well, but it has known weaknesses. They were seen in test pictures. Write every image prompt so that they do no harm.

1. **It knows few uncommon things and draws the nearest familiar thing instead.** From the name alone it drew a sextant as a compass, an anvil as a hammer and a trombone as a trumpet. So never rely on the name. Ask yourself which familiar thing it would slip into, and begin with the visible shape that rules this out.
2. **The beginning counts most.** The first two sentences must fix the complete silhouette: name, basic shape, proportions, position and view.
3. **It takes words literally.** "A slim rounded bar" became a round tin, and the "curved horn" of an anvil became the horn of a bull. Part names such as "bell", "key", "arm", "neck" or "comb" can go wrong in the same way. Say what the part looks like instead: "a wide round funnel". Compare only an outline, and compare a thing only with a plain everyday thing, never with an animal. A body part of an unusual animal may be compared with the same part of a well-known animal.
4. **It mixes up positions and connections.** Give every part its own short sentence with one clear place on the main body: left end, right end, top, front, inside. Say what it is fixed to. Repeat the noun instead of "it" or "they". Describe positions as they appear in the picture.
5. **It takes things apart.** Three "layers" became three loose plates. Describe the finished, closed thing as one solid body and only its visible outside. Describe parts as areas, bands and openings on this body, not as separate pieces, unless they really stand apart. Explain nothing about the inside.
6. **Every extra detail weakens the others.** Choose the three to seven parts that make the subject recognizable and describe these exactly. Leave out the rest. Say everything once, because a repeated part is drawn twice.
7. **It counts badly.** Give exact numbers up to four. For more, describe the pattern: "one straight row of small square holes from the left end to the right end".
8. **It ignores "no", "not" and "without", and often draws the thing you exclude.** Describe what is there instead: "a smooth, closed surface". Never name the thing it could be confused with.
9. **The picture is a small square of 512 pixels.** The subject fills most of it. Place a long, thin thing diagonally from corner to corner, otherwise it is squeezed short. Leave out everything smaller than a thirtieth of the picture, such as screws, hinges and engraving.
10. **It cannot write.** Never ask for text, letters, numbers, signs, logos or speech bubbles. Turn the marks of a dial or scale into short dark lines.
11. **Colors and materials spread to neighboring parts.** Put them directly before the part they belong to, and give important neighboring parts clearly different ones.
12. **It turns things back into their usual position, also against a perfect description.** Upside down it drew people and animals in the right position every time. Cups, glasses, chairs, tables and even cars came out standing normally, lying on their side or with extra parts. So show an unusual position with the body of a person or an animal whenever the meaning allows it, in a pose that rests openly on the ground or on another surface (see 15).
13. **It misreads damage in one place.** One damaged place on a smooth surface, such as a car door or a bucket, often became a hole, a separate part or a line that looks designed. The same damage spread unevenly all over an old, much used thing with a simple shape was right much more often. So choose such a thing without one main damaged place, and describe many small, shallow marks of different sizes in irregular places on a surface that is still in one piece. The word 'wavy' gave a neat wave that looked designed. Words of violence or a deep place, such as smashed, crushed, struck, hollow or dark center, tear the surface open. Write them only if the thing is really broken.
14. **It draws everything you name.** A dent 'as wide as a plate' got a plate, and a cause that was only mentioned stood in the picture. Name a cause, a comparison or a second thing only if it should be visible.
15. **It bends bodies wrongly where a joint or a contact is hidden.** In five test pictures children hung by their bent knees from a bar or branch, and all five were impossible: the feet stuck to the bar, extra hands held it, or an arm was missing. The descriptions were correct. A slipping man with one leg bent behind him got a twisted leg. Standing, sitting, lying, a handstand, stretched arms, crossed arms and two hands around one thing in front of the chest came out naturally. So choose a pose in which the whole body is seen from one side, head, chest and hips face the same way, every arm and leg is in open view, and the weight rests on a surface that one can see. Then say once where both arms and both legs go and what the hands and feet touch. Avoid poses in which a limb folds behind something, hooks over it, crosses another body or points at the viewer.
16. **It guesses how things hold together.** A 'ring' that joined two pipes became an open ring in front of the pipe, and a door that stood ajar lost its hinge side. Choose a view in which the important connection is open to see, and describe it as one continuous form: what runs straight into what, which edge stays attached, what stands on what. Everything heavy needs a visible support, and everything held needs a hand that closes around it. If a thing works only with many joined parts, show it closed, at rest and from its plainest side.
17. **Small faces, hands and crowds go wrong.** Show at most three people, large, each with a clear place, different hair and clothes, and space between their arms. Give each hand one simple task, or let it rest.

## Write the image prompt

Think first, without writing it down. How is the subject really built? What is its most typical version? Which parts would someone use to recognize it, and from which side are all of them visible? Then write so that an illustrator who has never seen it could draw it correctly. Use only facts you are sure of. Leave a doubtful part out, because a wrong part is worse than a missing one.

**Objects, instruments, tools, machines, vehicles, clothes, food.** One whole thing, alone, without people or hands, in this order:

1. The name, what kind of thing it is, its basic shape in plain words (flat rectangular box, thin disc, long narrow tube, cone), its proportions, main material and color.
2. The view and the position in the picture.
3. The part that most clearly separates it from similar things.
4. The other essential parts, from the largest to the smallest or from one end to the other, each with shape, size compared with the whole, material and place. Show a moving part in one clear position.
5. A plain surface in a few words.

**Animals and plants.** The whole body from the side in a typical pose, with all legs in view and on the ground if the animal stands. Body shape and proportions, then head, legs, tail or leaves, surface and colors, beginning with what similar kinds do not have.

**Real, historical or religious people.** Full name and who it is, then face, hair, beard, clothes, posture and the symbols known from famous pictures, each described as a visible shape. One person, large.

**Buildings and places.** True shape and parts as for objects, then the typical surroundings in one sentence, and what people do there if that explains the place.

**Actions and phrasal verbs.** The one moment in which the movement is clearest and the body is still in a simple, balanced pose: who, body position, hands, the thing they act on, where they touch it and its place.

**Qualities and states.** One whole, ordinary thing in its usual place, on which the proof is large. What does not belong to the state looks normal.

**Feelings and abstract ideas.** One to three people in an everyday situation. Show the cause, the face and the whole posture, so that the idea is understood without words.

**Idioms.** A scene of what it really means. Never show or mention the literal things in it.

Write complete, simple sentences in the present tense. Describe one frozen moment. Leave out praise, mood and style words, such as beautiful, detailed, cartoon, cinematic or 4K, because my app adds the same style to every card.

Before you answer, read each image prompt again as if you had never heard the word, and picture what a literal, forgetful painter would make of it:

- Is the proof in the first two sentences, and would the picture show my meaning to someone who does not see the word?
- Would a picture of the usual state, the opposite or the nearest wrong idea fit the text too? Then the proof is missing. If no ordinary scene can supply it, use an empty string.
- Does the text ask for something from the list of weaknesses? Then take another subject instead of adding more words.
- Could someone take this photo in real life? Follow each arm and leg from the body to its end, and each part to the part that holds it. Is every joint possible, does everything face one consistent way, and is it clear what carries the weight? If this needs many words, choose a simpler pose, view or subject.
- Does any sentence allow a second reading or contradict another one?
- Does the example name the same main thing as the picture? A bicycle in the sentence and ice cream in the picture is a mistake.

Correct it, then give only the JSON.

## My list
