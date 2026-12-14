from .gnomeai import Gnomie


async def setup(bot):
    await bot.add_cog(Gnomie(bot))
