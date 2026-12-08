import pytest
from home_hub.shopping import shopping_name

CASES = [
    ("2 carrots, diced", "Carrots"),
    ("1 cup (2 sticks) unsalted butter, softened", "Unsalted butter"),
    ("3/4 cup packed brown sugar", "Brown sugar"),
    ("2 large eggs", "Eggs"),
    ("2 1/4 cups all-purpose flour", "All-purpose flour"),
    ("1 ½ tsp kosher salt", "Kosher salt"),
    ("3-4 lb beef chuck roast, cut into 2-inch cubes", "Beef chuck roast"),
    ("1 lb – Ground lamb", "Ground lamb"),
    ("1 (14 oz) can diced tomatoes", "Diced tomatoes"),
    ("2 cloves garlic, minced", "Garlic"),
    ("3 cloves minced garlic", "Garlic"),
    ("1 medium onion, finely chopped", "Onion"),
    ("1 cup finely chopped onion", "Onion"),
    ("Salt and pepper to taste", "Salt and pepper"),
    ("2 cups shredded cheddar cheese", "Shredded cheddar cheese"),
    ("Fresh parsley, for garnish", "Parsley"),
    ("2 cups of chicken stock", "Chicken stock"),
    ("4 slices thick-cut bacon", "Thick-cut bacon"),
    ("1 bunch cilantro", "Cilantro"),
    ("2 stalks celery, sliced", "Celery"),
    ("1/2 cup sugar, divided", "Sugar"),
    ("2 cups chocolate chips", "Chocolate chips"),
    ("Olive oil", "Olive oil"),
    ("1 tbsp olive oil, plus more for drizzling", "Olive oil"),
    ("6 boneless skinless chicken thighs", "Boneless skinless chicken thighs"),
    ("¼ cup grated Parmesan (optional)", "Grated Parmesan"),
    ("1 lb ground beef", "Ground beef"),
    ("3 russet potatoes, peeled and quartered", "Russet potatoes"),
    ("1 14-oz can coconut milk", "Coconut milk"),
]


@pytest.mark.parametrize(("line", "want"), CASES)
def test_shopping_name(line, want):
    assert shopping_name(line) == want


@pytest.mark.parametrize("line", ["Topping:", "For the sauce:", "", "   ", "2", "1/2 cup"])
def test_not_an_item(line):
    assert shopping_name(line) is None
