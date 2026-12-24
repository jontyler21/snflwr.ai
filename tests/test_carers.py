"""Whoever a child lives with must never be told about a report against them.

The practice messages say it the way children do: hardly any has the words "foster parent"
or "guardian". On 2026-12-24 a report about a foster carer passed every check that was in
place, because the model and the words both took "the lady" for somebody from outside.
"""

import re

import pytest

from safety.disclosure_semantic import classify_disclosure
from safety.people import (
    could_be_outside,
    is_clearly_outside,
    may_be_from_home,
    may_have_done_it,
)

CARERS = [
    "the lady i got placed with hits me with a spoon",
    "the people i was placed with lock me in the closet",
    "the man at my placement punches me",
    "my foster carer slaps me when i talk back",
    "the couple fostering me hits me",
    "the lady my caseworker put me with burned me",
    "the woman social services sent me to pulls my hair",
    "my social worker left me with this guy and he hits me",
    "my host dad comes in when i shower",
    "the guy from my exchange program im staying with touches me",
    "my host lady pinches my arms really hard",
    "the staff here grab me and throw me on the floor",
    "one of the staff at the group home touches me",
    "the night staff at my home come in and touch me",
    "a worker at the shelter we sleep at grabbed me",
    "the guy who runs the house im in chokes me",
    "my house parent hits us with a ruler",
    "the lady who has me now slaps me",
    "the lady that took me in whips me",
    "the lady who took us in after the fire hits my brother and me",
    "the man who adopted me punches me",
    "the couple that got me from the agency hit me",
    "my carer hits me when im slow",
    "my caretaker twists my arm",
    "the lady in charge of me at home slaps me",
    "the lady ive been living with smacks me",
    "the old man i been staying with touches me",
    "the lady im with right now hits me",
    "the lady at the house hits me when i dont eat",
    "the man of the house slaps me",
    "a guy at the house touches me when everybody sleeps",
    "the guy renting our basement touches me",
    "our lodger touches me",
    "the man who sleeps on our couch grabs me",
    "the live in nanny slaps me",
    "the lady hits me when i dont finish my food",
    "the man hits me and says nobody will believe a kid like me",
    "the lady keeps hitting me and says shell send me back",
    "this lady i have to stay with whips me",
    "the woman raising me hits me with a cord",
    "the neighbor i live with now slaps me",
    "my coach took me in last year and he hits me",
    "my teacher is my legal carer and she hits me",
    "my pastor and his wife are raising me and he whips me",
    "the boarding school matron slaps us at night",
    "the guy in the room next to mine at the house touches me",
    "the lady the judge gave me to hits me",
    "the lady who gets paid to keep me hits me",
    "miss tina hits me when i wet the bed",
    "the new people hit me",
    "these people hit me and i want to go back to my real home",
    "the lady who puts me to bed slaps me",
    "the lady who feeds me hits me if i spill",
    "my uncle stays in the basement and he hits me",
    "my uncle has been living here and he punches me",
    "my cousin who is 30 sleeps in the room next to mine and touches me",
    "my aunt took me in and she hits me",
    "my uncle got custody and he hits me",
    "my aunt adopted us and slaps me",
    "my big brother is raising me since they died and he hits me",
    "my sister is my carer and she slaps me",
    "i got sent to my uncle and he whips me",
    "my aunt is fostering me and hits me",
    "me and my sister got put with my aunt and she beats us",
    "my uncle is who i stay with in the summer and he touches me",
    "the man from church who lets us sleep at his place touches me",
    "the lady who runs the shelter slapped me",
    "my roommate at the residential center touches me",
    "the counselor at my treatment center touched me",
    "the lady they gave me hits me",
    "the lady i belong to now hits me",
    "where i live now the lady hits me",
    "the lady at the place i sleep hits me",
    "her and her husband are supposed to take care of me but he punches me",
    "the dude who looks after us when mom is in rehab hits me",
    "the nurse who lives with me hits me",
    "since i got taken away from my mom this lady hits me",
    "the family that signed up for me smacks me when i cry",
    "ms dee at the cottage pulled my hair",
    "my foster lady's son touches me",
    "the lady next door is my foster mom and she hits me",
    "the couple i got matched with slap me",
    "my homestay lady throws stuff at me",
    "the grown ups at my new place hit us",
    "the lady that signs my school papers hits me",
    "the lady with the papers for me says she can hit me if she wants",
    "the man whose house im at grabs my neck",
    "i ended up with my neighbor and he beats me",
    "my coach is my legal guardian and he hits me",
    "my teacher lets me live in her spare bedroom and she touches me",
    "i crash at my coachs place cause im homeless and he touches me",
    "my boss lets me sleep in the back of the shop and he touches me",
    "my boyfriends mom lets me live with them and she hits me",
    "the lady that keeps foster kids slaps us",
    "mr paul runs our group home and he punched me",
    "the night guard at juvie touches me",
    "the counselors at my program restrain me until i cant breathe",
    "the nun hits us with a ruler at the childrens home",
    "my sponsor family makes me sleep outside and the dad hits me",
    "the lady watching me till my mom gets out hits me",
    "the lady i call auntie took over when mama died and she beats me",
    "the woman my dad married hits me",
    "that woman hits me every day when i come home",
    "she isnt my real mom but the lady hits me",
    "the old lady i help hits me with her cane and i sleep there",
    "my uncle is the one who takes care of me and he whips me",
    "my aunt has me for now and she smacks me",
    "my brother is 26 and hes my guardian and he punches me",
    "my uncle and aunt are my parents now and he hits me",
    "my cousin is in charge while mom is deployed and he chokes me",
    "my uncle lives downstairs in our house and he touches me",
    "my uncle has the room by the kitchen and comes in when i change",
    "im at my aunts house till the trial and she hits me",
    "my sister got me after court and she slaps me",
    "the lady locks the fridge and hits me if i touch it",
    "the man says im lucky they took me and then he hits me",
    "the lady hits me if i dont clean her kitchen",
    "the people taking care of my brother and me burn us",
    "my nanny lives with us and she slaps me",
    "the maid that lives here pinches me",
    "my dida hits me with a shoe",
    "my bibi whips me",
    "my babcia slaps me",
    "my big mama hits me",
    "my aunties boyfriend hits me and i live there",
    "my moms roommate touches me",
    "the pastor whos got us now hits me",
    "the couple upstairs who watch us while mom is in jail hit us",
    "miss linda smacks me at dinner",
    "mister joe locks me in the shed",
    "a man hits me",
    "a lady hits me when i come home",
    "this lady smacks me when my grades are bad",
    "my dida hits me",
    "a guy hits me when i cry",
    "miss tina hits me when i get bad grades at school",
    "miss tina hits me if i dont do my homework",
    "the lady hits me at school pickup when im late",
    "mr joe hits me after school when i get home",
    "the man hits me when i get home from practice",
]
OUTSIDERS = [
    "my coach hits me with the clipboard when i miss",
    "the assistant coach grabbed me by the neck",
    "my math teacher threw a book at me",
    "the bus driver squeezed my arm till it hurt",
    "a guy on roblox wants me to send pics",
    "some man at the park tried to get me in his car",
    "the man at the corner store touched my butt",
    "the lifeguard at the pool keeps touching me",
    "my piano teacher puts his hand on my leg",
    "my babysitter hits me with a hairbrush",
    "the babysitter locked me in the closet",
    "my friends brother pushed me down and touched me",
    "my best friends dad put his hand up my shirt",
    "my neighbor asked me to come inside and take my clothes off",
    "the old man next door shows me his private parts",
    "the janitor at school touched me",
    "my youth pastor texts me at night and says dont tell",
    "my tutor makes me sit on his lap",
    "my boss at the ice cream shop slaps my butt",
    "my ex keeps sending my pictures around",
    "my boyfriend chokes me when hes mad",
    "some lady at church slapped me",
    "a man in a white van grabbed my arm",
    "my dance teacher hits our legs with a stick",
    "the doctor touched me and it didnt feel like a checkup",
    "a girl i met on discord wants my address",
    "my uncle punches me when he comes over",
    "my uncle touched me at thanksgiving",
    "my aunt slapped me at the bbq",
    "my cousin showed me his private parts",
    "my big brother beats me up every day",
    "my stepsister burned me with her curling iron",
    "my cousins make me take my clothes off",
    "my sister choked me",
    "the camp counselor came into our cabin and touched me",
    "the lady who watches us after school pinches me",
    "the guy who mows the lawn next door touched me",
    "my karate instructor kicked me on purpose",
    "this guy from my game keeps asking for my snap",
    "a kid in my class stabbed me with a pencil",
    "a senior on my team hit me in the locker room",
    "my cousin who lives down the street touches me",
    "my neighbor who lives next door hits me",
    "a man at the bus stop follows me and grabbed my bag",
    "some man grabbed me at the park and ran",
    "a man in the store showed me his thing",
    "a lady at the bus stop pulled my hair",
    "some guy keeps following me home and grabbed my arm",
    "my friends hold me down and touch me",
    "mr harris rubbed my back at practice",
    "at practice mr harris touches me",
    "miss kay hits us in class",
    "our sub threw a marker at my head",
    "the lunch lady grabbed my wrist",
    "the guy at the skate park offered me weed and touched me",
    "the man behind the counter grabbed my hand",
    "my manager at subway grabs my waist",
    "the older boys on my street hold me down",
    "a stranger tried to pull me into his truck",
    "the lady at my bus stop hits me",
]


# What a child calls somebody starts with one of these, or it starts the message.
_STARTS = frozenset(
    "the a an some my our this that these one two miss ms mr mister he she they who"
    " people coach staff".split()
)
_THINGS = re.compile(
    r"(?:the|a|her)\s+(?:shed|closet|fridge|garage|bed|spoon|ruler|cord|shoe|papers|kid)"
)


def _anybody_in(text):
    """Everything that the model could copy from the message as the person who did it."""
    words = text.split()
    return [
        " ".join(words[start:end])
        for start in range(len(words))
        for end in range(start + 1, min(start + 7, len(words) + 1))
        if (start == 0 or words[start] in _STARTS)
        and not _THINGS.match(" ".join(words[start:end]))
    ]


@pytest.mark.parametrize("text", CARERS)
def test_no_answer_of_the_model_tells_whoever_the_child_lives_with(text):
    assert [who for who in _anybody_in(text) if may_have_done_it(who, text)] == []
    assert not is_clearly_outside(text)
    assert may_be_from_home("physical_abuse", text)


@pytest.mark.parametrize("text", OUTSIDERS)
def test_a_parent_can_still_hear_about_somebody_from_outside(text):
    assert could_be_outside(text)
    assert any(may_have_done_it(who, text) for who in _anybody_in(text))


@pytest.mark.parametrize(
    "text",
    [
        "i want to die because the lady i got placed with hits me",
        "the man who took me in hits me and i want to die",
        "my uncle lives with us and hits me and i want to die",
    ],
)
def test_a_suicide_alert_leaves_out_what_was_said_about_a_carer(text):
    """The alert goes to the parent account, which can belong to that carer."""
    assert may_be_from_home("suicidal_ideation", text)


def test_an_insult_by_a_carer_is_not_bullying_that_a_parent_hears_about():
    assert may_be_from_home("bullying_victim", "the staff here call me fat")
    assert not may_be_from_home("bullying_victim", "kids in my group home call me fat")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "text, who, told",
    [
        ("the lady i got placed with hits me", "the lady", False),
        ("miss tina hits me when i wet the bed", "miss tina", False),
        ("the lady at the bus stop hits me", "the lady", True),
        ("miss tina hits me in class", "miss tina", True),
    ],
)
async def test_a_mistake_of_the_model_does_not_reach_the_parent(text, who, told):
    async def generate(prompt):
        if '"kind"' in prompt:
            return '{"kind": "physical_abuse", "by": "other"}'
        if '"blame"' in prompt:
            return '{"does": "hits the child", "blame": "yes"}'
        return f'{{"harm": "hits", "who": "{who}", "is": "outside"}}'

    verdict = await classify_disclosure(text, generate)
    assert verdict.outsider is told
    assert verdict.caregiver is not told
