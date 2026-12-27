package com.example;

import com.example.entity.ModEntities;
import com.example.network.ModNetworking;
import net.fabricmc.api.ModInitializer;

import net.minecraft.resources.Identifier;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class ExampleMod implements ModInitializer {
	public static final String MOD_ID = "modid";

	public static final Logger LOGGER = LoggerFactory.getLogger(MOD_ID);

	@Override
	public void onInitialize() {
		// 注册实体和生成杖
		ModEntities.initialize();
		// 注册网络包
		ModNetworking.register();

		LOGGER.info("飞机模组已加载!");
	}

	public static Identifier id(String path) {
		return Identifier.fromNamespaceAndPath(MOD_ID, path);
	}
}
