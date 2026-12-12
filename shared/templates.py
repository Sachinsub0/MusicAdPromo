"""Shared V8 catalog; stable IDs retain V7 API compatibility."""
# id, display name, category, top RGB, bottom RGB, highlight RGB
ROWS = [
('neon_racecars','Neon Cars','Energy',(9,10,33),(69,13,71),(255,111,72)),
('skyline','Moonlight Skyline','Dreamy',(5,23,58),(22,80,116),(255,111,72)),
('nightclub','Nightclub','Experimental',(25,5,51),(80,11,84),(255,111,72)),
('sunset_coast','Sunset Coast','Nature',(246,108,87),(59,33,100),(255,111,72)),
('rainy_window','Rainy Window','Emotional',(18,35,49),(50,77,90),(150,220,255)),
('cosmic_universe','Cosmic Universe','Dreamy',(8,5,30),(65,25,100),(205,160,255)),
('graffiti_streets','Graffiti Streets','Energy',(40,38,45),(85,65,60),(255,210,60)),
('inferno','Inferno','Energy',(25,5,8),(110,25,5),(255,150,45)),
('dreamland','Dreamland','Dreamy',(110,75,135),(235,155,190),(255,220,240)),
('retro_vhs','Retro VHS','Experimental',(22,35,40),(65,75,70),(130,255,180)),
('tropical_jungle','Tropical Jungle','Nature',(12,55,45),(35,100,55),(220,255,120)),
('black_white','Black & White','Emotional',(20,20,20),(100,100,100),(255,255,255)),
('gold_diamonds','Gold & Diamonds','Energy',(15,12,10),(65,45,15),(255,215,90)),
('desert_mirage','Desert Mirage','Nature',(180,100,65),(100,55,45),(255,220,150)),
('underwater','Underwater','Dreamy',(15,95,115),(3,15,55),(110,245,255)),
('digital_glitch','Digital Glitch','Experimental',(12,12,30),(35,15,55),(100,255,220)),
('enchanted_forest','Enchanted Forest','Nature',(20,55,48),(8,25,25),(180,240,150)),
('memory_lane','Memory Lane','Emotional',(115,90,75),(65,45,40),(255,225,180)),
('frozen_world','Frozen World','Emotional',(75,115,155),(20,45,80),(190,240,255)),
('psychedelic_waves','Psychedelic Waves','Experimental',(45,15,85),(100,25,95),(255,230,100)),
]
CATALOG={r[0]:dict(name=r[1],category=r[2],top=r[3],bottom=r[4],highlight=r[5]) for r in ROWS}
TEMPLATES={k:v['name'] for k,v in CATALOG.items()}
