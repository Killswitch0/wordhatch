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
- `example`: one natural sentence of 6 to 14 words with the word in the same sense. If my list gives an example, copy it unchanged.
- `image_prompt`: plain English in one paragraph. Usually 100 to 200 words for a thing with several parts, 50 to 120 for a simple thing or a scene, never more than 280 words or 1,700 characters. Use an empty string if no picture can show the meaning, as with "although".
- Inside a text, use single quotes and no line breaks, so that the JSON stays valid.
- Describe the last item as carefully and in as much detail as the first. Never shorten descriptions to fit more items in.
- If the list is too long for one answer, stop after a complete object and close the array. When I write "continue", go on with the next item in a new array.

## Choose the meaning

A meaning, an example or a hint in brackets decides the sense. Otherwise use the most common everyday sense. If a word is in my list twice with different hints, write a separate object for each. The meaning, the example and the picture must always show the same sense.

## Find what must be visible

A good picture shows the meaning at once and is easy to remember. For each item, first settle three things for yourself:

1. **The familiar situation.** Where do people most often see this in everyday life? Take that ordinary thing or moment, in a believable place and with its usual cause if that helps. Everything must be physically possible. Never invent a strange object or scene when a common one shows the meaning.
2. **The condition that makes it true.** What must be seen so that the word fits, and the usual state and the opposite do not? It can be which part is on top, where something points or moves, what touches what, who acts on whom, or what has changed.
3. **The nearest wrong idea.** What similar state, action or thing could the picture be mistaken for? Find the visible difference, often what stays whole, connected or unchanged, and describe it. Avoid every word that would also fit the wrong idea.

Then write it for the image model:

- Put the condition into the first two sentences. The image model often turns an unusual state back into the usual one, so a state word alone is not enough.
- **Position, direction, order:** plain geometry. Write "the left half of the paper lies flat on the right half, with one sharp edge on the left", not only "a folded paper".
- **A changed surface or shape, such as damage, wear or pressure:** say in everyday words what the material does and what caused it, on the whole familiar thing: "a paper bag that someone has crushed, full of creases". Do not describe the changed place as a shape of its own with an edge, a depth or a center, because the model then cuts it out or adds it as a separate part.
- Choose a subject that is often photographed in exactly this state. A person, an animal or a simple thing often works better than furniture.
- Show the state clearly but in a normal degree. An extreme form soon looks like something else.
- For a movement or change, show the moment in which start, direction and result can all be seen.

## Know the image model

It is FLUX.2 klein 4B, a small, fast model. It paints beautifully and follows clear shapes well, but it has known weaknesses. Write every image prompt so that they do no harm.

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
12. **Small faces, hands and crowds go wrong.** Show at most three people, large, each with a clear place, different hair and clothes, and a simple position of the hands.

## Write the image prompt

Think first, without writing it down. How is the subject really built? What is its most typical version? Which parts would someone use to recognize it, and from which side are all of them visible? Then write so that an illustrator who has never seen it could draw it correctly. Use only facts you are sure of. Leave a doubtful part out, because a wrong part is worse than a missing one.

**Objects, instruments, tools, machines, vehicles, clothes, food.** One whole thing, alone, without people or hands, in this order:

1. The name, what kind of thing it is, its basic shape in plain words (flat rectangular box, thin disc, long narrow tube, cone), its proportions, main material and color.
2. The view and the position in the picture.
3. The part that most clearly separates it from similar things.
4. The other essential parts, from the largest to the smallest or from one end to the other, each with shape, size compared with the whole, material and place. Show a moving part in one clear position.
5. A plain surface in a few words.

**Animals and plants.** The whole body from the side in a typical pose. Body shape and proportions, then head, legs, tail or leaves, surface and colors, beginning with what similar kinds do not have.

**Real, historical or religious people.** Full name and who it is, then face, hair, beard, clothes, posture and the symbols known from famous pictures, each described as a visible shape. One person, large.

**Buildings and places.** True shape and parts as for objects, then the typical surroundings in one sentence, and what people do there if that explains the place.

**Actions and phrasal verbs.** The one moment in which the movement is clearest: who, body position, hands, the thing they act on and its place.

**Qualities and states.** The most typical everyday example, on one whole, ordinary thing in its usual place. The rest of the thing looks normal, so that the change stands out.

**Feelings and abstract ideas.** One to three people in an everyday situation. Show the cause, the face and the whole posture, so that the idea is understood without words.

**Idioms.** A scene of what it really means. Never show or mention the literal things in it.

Write complete, simple sentences in the present tense. Describe one frozen moment. Leave out praise, mood and style words, such as beautiful, detailed, cartoon, cinematic or 4K, because my app adds the same style to every card.

Before you answer, read each image prompt again as if you had never heard of the subject. Would the text alone lead to the right thing? Would a picture of the usual state, the opposite or the nearest wrong idea fit it too? Then the condition is missing. Could this exist in real life? Does any word or sentence allow a second reading? Do two sentences contradict each other? Correct it, then give only the JSON.

## My list
